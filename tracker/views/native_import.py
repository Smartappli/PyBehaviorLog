"""Normalize native BORIS projects into the PyBehaviorLog exchange schema."""

from __future__ import annotations

import re
from collections import defaultdict

from tracker.models import Behavior, IndependentVariableDefinition, ObservationEvent

from .constants import BORIS_LATEST_COMPATIBLE_VERSION, NO_FOCAL_SUBJECT_LABEL
from .import_values import (
    _coerce_name_list,
    _coerce_named_items,
    _native_boris_media_entries,
    _resolve_behavior_name,
    _resolve_event_kind_token,
)
from .media import _choose_unique_shortcut


def _is_native_boris_project_payload(payload: dict) -> bool:
    return isinstance(payload, dict) and (
        'behaviors_conf' in payload
        or 'subjects_conf' in payload
        or 'project_format_version' in payload
    )


def _native_boris_schema(payload: dict) -> str:
    version_token = str(payload.get('project_format_version') or '').strip()
    version_match = re.match(r'(\d+)', version_token)
    return f'boris-project-v{version_match.group(1) if version_match else "9"}'


def _clean_boris_modifier_value(value: object) -> tuple[str, str]:
    token = str(value or '').strip()
    if not token or token.casefold() == 'none':
        return '', ''
    if token.endswith(')'):
        # A name may contain closed parentheses. The shortcut may contain an opening one.
        opening = token.find('(', token.rfind(')', 0, -1) + 1)
        if 0 <= opening < len(token) - 2:
            name = token[:opening].rstrip()
            if '\n' not in name:
                return name, token[opening + 1 : -1].strip()[:1]
    return token, ''


def _split_boris_modifier_tokens(value: object) -> list[str]:
    results = []
    for token in _coerce_name_list(value):
        cleaned, _key = _clean_boris_modifier_value(token)
        if cleaned:
            results.append(cleaned)
    return list(dict.fromkeys(results))


def _map_boris_variable_type(value: object) -> str:
    variable_type = str(value or '').strip().casefold().replace('_', ' ')
    if 'numeric' in variable_type or variable_type == 'duration':
        return IndependentVariableDefinition.TYPE_NUMERIC
    if 'set' in variable_type:
        return IndependentVariableDefinition.TYPE_SET
    if 'bool' in variable_type:
        return IndependentVariableDefinition.TYPE_BOOLEAN
    if 'timestamp' in variable_type or 'date' in variable_type:
        return IndependentVariableDefinition.TYPE_TIMESTAMP
    if 'long' in variable_type:
        return IndependentVariableDefinition.TYPE_LONGTEXT
    return IndependentVariableDefinition.TYPE_TEXT


def _clean_boris_color(value: object, default: str = '#0f766e') -> str:
    token = str(value or '').strip()
    if re.fullmatch(r'#[0-9a-fA-F]{6}', token):
        return token
    return default


def _native_boris_category_items(payload: dict) -> dict[str, dict]:
    categories: dict[str, dict] = {}
    for index, item in enumerate(
        _coerce_named_items(payload.get('behavioral_categories_config')), start=1
    ):
        name = str(item.get('name') or '').strip()
        if not name:
            continue
        categories[name] = {
            'name': name,
            'color': _clean_boris_color(item.get('color')),
            'sort_order': index,
        }
    for index, name in enumerate(_coerce_name_list(payload.get('behavioral_categories')), start=1):
        category_name = str(name).strip()
        if not category_name:
            continue
        categories.setdefault(
            category_name,
            {'name': category_name, 'color': '#0f766e', 'sort_order': index},
        )
    return categories


def _native_boris_event_items(
    observation: dict,
    *,
    behavior_modes: dict[str, str],
    observation_label: str,
) -> list[dict]:
    rows = []
    open_states: dict[tuple[str, str, str], bool] = defaultdict(bool)
    observation_type = str(observation.get('type') or '').upper()
    for raw_event in observation.get('events') or []:
        fields = _native_event_fields(raw_event, observation_type)
        if not fields or not fields['behavior']:
            continue
        behavior_code = fields['behavior']
        frame_index, image_path = _native_frame(fields['frame'], fields['image'])
        subject_token = fields['subject']
        modifiers = _split_boris_modifier_tokens(fields['modifier'])
        state_key = (subject_token, behavior_code, '|'.join(modifiers))
        event = {
            'time': fields['time'],
            'behavior': behavior_code,
            'event_kind': _native_state_transition(
                behavior_modes.get(behavior_code), fields['kind'], state_key, open_states
            ),
            'modifiers': modifiers,
            'subjects': []
            if subject_token.casefold() in {'', NO_FOCAL_SUBJECT_LABEL.casefold()}
            else [subject_token],
            'comment': str(fields['comment'] or ''),
        }
        if frame_index not in {None, ''}:
            event['frame_index'] = frame_index
        if image_path not in {None, ''}:
            event['image_path'] = str(image_path)
        if observation_label:
            event['observation_id'] = observation_label
        rows.append(event)
    return rows


def _native_state_transition(behavior_mode, explicit_kind, state_key, open_states):
    if behavior_mode in {None, Behavior.MODE_POINT}:
        event_kind = ObservationEvent.KIND_POINT
    elif explicit_kind in {ObservationEvent.KIND_START, ObservationEvent.KIND_STOP}:
        event_kind = explicit_kind
    else:
        event_kind = (
            ObservationEvent.KIND_STOP if open_states[state_key] else ObservationEvent.KIND_START
        )
        open_states[state_key] = not open_states[state_key]
    return event_kind


def normalize_native_boris_project_payload(payload: dict) -> dict:
    """Convert a native BORIS .boris JSON project into the internal exchange profile."""
    category_items = _native_boris_category_items(payload)
    modifiers, used_modifier_keys, behavior_modes, behaviors = _read_native_ethogram(
        payload, category_items
    )

    observations = _read_native_observations(payload, modifiers, used_modifier_keys, behavior_modes)

    variables = _read_native_variables(payload)

    subjects = _read_native_subjects(payload)

    return {
        'schema': _native_boris_schema(payload),
        'source_application': 'BORIS',
        'source_application_version': BORIS_LATEST_COMPATIBLE_VERSION,
        'source_project_format_version': payload.get('project_format_version', ''),
        'project': {
            'name': payload.get('project_name') or 'Imported BORIS project',
            'description': payload.get('project_description', ''),
        },
        'categories': sorted(
            category_items.values(), key=lambda item: (item.get('sort_order', 0), item['name'])
        ),
        'subjects': subjects,
        'behaviors': behaviors,
        'modifiers': list(modifiers.values()),
        'variables': variables,
        'observations': observations,
    }


def _read_native_subjects(payload):
    subjects = []
    for index, item in enumerate(_coerce_named_items(payload.get('subjects_conf')), start=1):
        name = str(item.get('name') or '').strip()
        if not name:
            continue
        subjects.append(
            {
                'name': name,
                'description': item.get('description', ''),
                'key_binding': str(item.get('key') or '')[:1],
                'sort_order': index,
            }
        )
    return subjects


def _read_native_variables(payload):
    variables = []
    for index, item in enumerate(
        _coerce_named_items(payload.get('independent_variables'), label_mode=True), start=1
    ):
        label = item.get('label') or item.get('name')
        if not label:
            continue
        variables.append(
            {
                'label': label,
                'description': item.get('description', ''),
                'value_type': _map_boris_variable_type(item.get('type')),
                'set_values': [
                    value.strip()
                    for value in str(item.get('possible values') or '').split(',')
                    if value.strip()
                ],
                'default_value': item.get('default value', ''),
                'sort_order': index,
            }
        )
    return variables


def _read_native_observations(payload, modifiers, used_modifier_keys, behavior_modes):
    observations = []
    for observation_label, observation in (payload.get('observations') or {}).items():
        if not isinstance(observation, dict):
            continue
        _register_observation_modifiers(observation, modifiers, used_modifier_keys)

        media_entries = _native_boris_media_entries(observation)
        media_paths = [item['path'] for item in media_entries]
        media_titles = [item['title'] for item in media_entries]
        media_info = (
            observation.get('media_info') if isinstance(observation.get('media_info'), dict) else {}
        )
        observations.append(
            {
                'title': str(observation_label),
                'description': observation.get('description', ''),
                'date': observation.get('date'),
                'observation_type': observation.get('type'),
                'time_offset_seconds': observation.get('time offset', 0),
                'primary_video': media_titles[0] if media_titles else '',
                'primary_media_path': media_paths[0] if media_paths else '',
                'synced_videos': media_titles,
                'media_paths': media_paths,
                'media_info': media_info,
                'variables': observation.get('independent_variables', {}),
                'events': _native_boris_event_items(
                    observation,
                    behavior_modes=behavior_modes,
                    observation_label=str(observation_label),
                ),
            }
        )
    return observations


def _register_observation_modifiers(observation, modifiers, used_keys):
    for event in observation.get('events') or []:
        if isinstance(event, dict):
            source = event.get('modifiers')
        elif isinstance(event, list) and len(event) > 3:
            source = event[3]
        else:
            continue
        for name in _split_boris_modifier_tokens(source):
            _register_native_modifier(modifiers, used_keys, name)


def _read_native_ethogram(payload, category_items):
    used_behavior_keys: set[str] = set()
    used_modifier_keys: set[str] = set()
    behaviors = []
    modifiers: dict[str, dict] = {}
    behavior_modes: dict[str, str] = {}
    for index, item in enumerate(_coerce_named_items(payload.get('behaviors_conf')), start=1):
        code = str(item.get('code') or item.get('name') or '').strip()
        if not code:
            continue
        raw_type = str(item.get('type') or '').casefold()
        mode = Behavior.MODE_STATE if 'state' in raw_type else Behavior.MODE_POINT
        behavior_modes[code] = mode
        category = str(item.get('category') or '').strip()
        if category:
            category_items.setdefault(
                category,
                {
                    'name': category,
                    'color': '#0f766e',
                    'sort_order': len(category_items) + 1,
                },
            )
        key_binding = _native_shortcut(
            code, str(item.get('key') or '').strip()[:1], used_behavior_keys
        )
        behaviors.append(
            {
                'name': code,
                'description': item.get('description', ''),
                'key_binding': key_binding,
                'mode': mode,
                'category': category or None,
                'sort_order': index,
            }
        )
        _read_native_modifiers(item, modifiers, used_modifier_keys)
    return modifiers, used_modifier_keys, behavior_modes, behaviors


def _native_event_fields(raw_event, observation_type):
    if isinstance(raw_event, dict):
        return {
            'time': raw_event.get('timestamp_seconds', raw_event.get('time')),
            'behavior': _resolve_behavior_name(raw_event),
            'subject': str(raw_event.get('subject') or '').strip(),
            'kind': _resolve_event_kind_token(
                raw_event.get('event_kind') or raw_event.get('status') or raw_event.get('type')
            ),
            'modifier': raw_event.get('modifiers') or raw_event.get('modifier') or '',
            'comment': raw_event.get('comment')
            or raw_event.get('note')
            or raw_event.get('remarks')
            or '',
            'frame': raw_event.get('frame_index') or raw_event.get('frame'),
            'image': raw_event.get('image_path') or raw_event.get('frame_file'),
        }
    if isinstance(raw_event, list) and len(raw_event) >= 3:
        return _native_list_event_fields(raw_event, observation_type)
    return None


def _native_list_event_fields(row, observation_type):
    extra = row[5] if len(row) > 5 else None
    last = row[6] if len(row) > 6 else None
    if observation_type == 'IMAGES':
        kind, frame, image = None, extra, last
    else:
        kind = _resolve_event_kind_token(extra)
        frame = extra if last is None and kind is None else last
        image = None
    return {
        'time': row[0],
        'behavior': str(row[2] or '').strip(),
        'subject': str(row[1] or '').strip(),
        'kind': kind,
        'modifier': row[3] if len(row) > 3 else '',
        'comment': row[4] if len(row) > 4 else '',
        'frame': frame,
        'image': image,
    }


def _native_frame(frame_index, image_path):
    try:
        frame_index = int(frame_index) if frame_index not in {None, ''} else None
    except (TypeError, ValueError):
        if image_path is None and frame_index not in {None, ''}:
            image_path = frame_index
        frame_index = None
    return frame_index, image_path


def _read_native_modifiers(item, modifiers, used_modifier_keys):
    modifier_sets = item.get('modifiers') if isinstance(item.get('modifiers'), dict) else {}
    for modifier_set in modifier_sets.values():
        if not isinstance(modifier_set, dict):
            continue
        for raw_value in modifier_set.get('values') or []:
            modifier_name, modifier_key = _clean_boris_modifier_value(raw_value)
            _register_native_modifier(
                modifiers,
                used_modifier_keys,
                modifier_name,
                key=modifier_key,
                description=modifier_set.get('name', ''),
            )


def _register_native_modifier(modifiers, used_keys, name, *, key='', description=''):
    if name and name not in modifiers:
        modifiers[name] = {
            'name': name,
            'description': description,
            'key_binding': _native_shortcut(name, key, used_keys),
            'sort_order': len(modifiers) + 1,
        }


def _native_shortcut(name, preferred, used_keys):
    key = preferred.upper()
    if key and key not in used_keys:
        used_keys.add(key)
        return key
    return _choose_unique_shortcut(name, used_keys)
