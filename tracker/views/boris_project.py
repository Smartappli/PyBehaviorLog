"""Build portable and native BORIS project documents."""

from __future__ import annotations

from pathlib import Path

from django.utils.translation import gettext as _

from tracker.models import (
    Behavior,
    IndependentVariableDefinition,
    ObservationEvent,
    ObservationSession,
    Project,
)

from .constants import (
    BORIS_EVENT_KIND_LABELS,
    BORIS_LATEST_COMPATIBLE_VERSION,
    BORIS_NATIVE_EXPORT_PROFILES,
    BORIS_NATIVE_PROJECT_FORMAT_VERSION,
    BorisNativeExportProfile,
    BorisNativeMediaContext,
)
from .ethograms import (
    build_ethogram_payload,
)
from .media import (
    _media_kind_from_name,
    _relative_media_path,
)
from .media_fields import (
    _session_frame_rate_value,
    _session_media_duration_value,
)
from .session_data import (
    build_boris_like_payload,
)


def build_project_boris_payload(project: Project) -> dict:
    """Build a richer BORIS-compatible project payload for exchange."""
    sessions = [
        build_boris_like_payload(session)
        for session in project.sessions.select_related('observer', 'video').prefetch_related(
            'events__behavior',
            'events__subjects',
            'events__modifiers',
            'annotations',
            'video_links__video',
        )
    ]
    payload = build_ethogram_payload(project)
    payload.update(
        {
            'schema': 'boris-project-v3',
            'boris_compatibility_target': BORIS_LATEST_COMPATIBLE_VERSION,
            'subjects': [
                {
                    'name': subject.name,
                    'description': subject.description,
                    'groups': [
                        group.name for group in subject.groups.order_by('sort_order', 'name')
                    ],
                    'key_binding': subject.key_binding,
                    'color': subject.color,
                }
                for subject in project.subjects.prefetch_related('groups').order_by(
                    'sort_order', 'name'
                )
            ],
            'subject_groups': [
                {
                    'name': group.name,
                    'description': group.description,
                    'color': group.color,
                }
                for group in project.subject_groups.order_by('sort_order', 'name')
            ],
            'variables': [
                {
                    'label': definition.label,
                    'description': definition.description,
                    'value_type': definition.value_type,
                    'set_values': definition.value_options,
                    'default_value': definition.default_value,
                }
                for definition in project.variable_definitions.order_by('sort_order', 'label')
            ],
            'observation_templates': [
                {
                    'name': template.name,
                    'description': template.description,
                    'default_session_kind': template.default_session_kind,
                    'behaviors': list(
                        template.behaviors.order_by('sort_order', 'name').values_list(
                            'name', flat=True
                        )
                    ),
                    'modifiers': list(
                        template.modifiers.order_by('sort_order', 'name').values_list(
                            'name', flat=True
                        )
                    ),
                    'subjects': list(
                        template.subjects.order_by('sort_order', 'name').values_list(
                            'name', flat=True
                        )
                    ),
                    'variable_definitions': list(
                        template.variable_definitions.order_by('sort_order', 'label').values_list(
                            'label', flat=True
                        )
                    ),
                }
                for template in project.observation_templates.prefetch_related(
                    'behaviors', 'modifiers', 'subjects', 'variable_definitions'
                ).order_by('name')
            ],
            'sessions': sessions,
            'media_files': [
                {
                    'title': video.title,
                    'relative_path': _relative_media_path(video),
                    'media_kind': _media_kind_from_name(_relative_media_path(video)),
                }
                for video in project.videos.order_by('title')
            ],
        }
    )
    return payload


def _normalize_boris_native_export_profile(profile: str | int | None) -> str:
    token = str(profile or '9').strip().lower()
    token = token.removeprefix('boris').removeprefix('v').strip('-_ ')
    if token in BORIS_NATIVE_EXPORT_PROFILES:
        return token
    raise ValueError(_('Unsupported BORIS export profile.'))


def _boris_native_variable_type(definition: IndependentVariableDefinition) -> str:
    mapping = {
        IndependentVariableDefinition.TYPE_NUMERIC: 'numeric',
        IndependentVariableDefinition.TYPE_SET: 'value from set',
        IndependentVariableDefinition.TYPE_TIMESTAMP: 'timestamp',
    }
    return mapping.get(definition.value_type, 'text')


def _boris_native_subjects(project: Project) -> dict[str, dict]:
    return {
        str(index): {
            'key': subject.key_binding or '',
            'name': subject.name,
            'description': subject.description,
        }
        for index, subject in enumerate(project.subjects.order_by('sort_order', 'name'))
    }


def _boris_native_modifier_set(project: Project) -> dict[str, dict]:
    values = []
    for modifier in project.modifiers.order_by('sort_order', 'name'):
        value = modifier.name
        if modifier.key_binding:
            value = f'{modifier.name} ({modifier.key_binding})'
        values.append(value)
    if not values:
        return {}
    return {'0': {'name': 'Modifiers', 'type': 0, 'values': values}}


def _boris_native_behaviors(project: Project) -> dict[str, dict]:
    modifier_set = _boris_native_modifier_set(project)
    return {
        str(index): {
            'type': (
                BORIS_EVENT_KIND_LABELS[ObservationEvent.KIND_START]
                if behavior.mode == Behavior.MODE_STATE
                else BORIS_EVENT_KIND_LABELS[ObservationEvent.KIND_POINT]
            ),
            'key': behavior.key_binding or '',
            'code': behavior.name,
            'description': behavior.description,
            'color': behavior.color,
            'category': behavior.category.name if behavior.category else '',
            'modifiers': modifier_set,
            'excluded': '',
            'coding map': '',
        }
        for index, behavior in enumerate(
            project.behaviors.select_related('category').order_by('sort_order', 'name')
        )
    }


def _boris_native_independent_variables(project: Project) -> dict[str, dict]:
    return {
        str(index): {
            'label': definition.label,
            'description': definition.description,
            'type': _boris_native_variable_type(definition),
            'default value': definition.default_value,
            'possible values': ','.join(definition.value_options),
        }
        for index, definition in enumerate(
            project.variable_definitions.order_by('sort_order', 'label')
        )
    }


def _boris_native_category_config(project: Project) -> dict[str, dict]:
    return {
        str(index): {'name': category.name, 'color': category.color}
        for index, category in enumerate(project.categories.order_by('sort_order', 'name'))
    }


def _boris_native_media_context(session: ObservationSession) -> BorisNativeMediaContext:
    media_paths = tuple(
        path for video in session.all_videos_ordered if (path := _relative_media_path(video))
    )
    image_paths = tuple(path for path in media_paths if _media_kind_from_name(path) == 'image')
    is_image_observation = (
        session.session_kind != ObservationSession.KIND_LIVE
        and bool(media_paths)
        and len(media_paths) == len(image_paths)
    )
    return BorisNativeMediaContext(
        media_paths=media_paths,
        image_paths=image_paths,
        is_image_observation=is_image_observation,
    )


def _boris_native_image_directories(media_context: BorisNativeMediaContext) -> list[str]:
    directories = []
    for path in media_context.image_paths:
        directory = str(Path(path).parent).replace('\\', '/')
        directories.append('' if directory == '.' else directory)
    return list(dict.fromkeys(directories))


def _boris_native_media_file_map(
    session: ObservationSession, media_context: BorisNativeMediaContext
) -> dict[str, list[str]] | list:
    if session.session_kind == ObservationSession.KIND_LIVE:
        return []
    if media_context.is_image_observation:
        return {}
    if not media_context.media_paths:
        return {'1': []}
    return {str(index): [path] for index, path in enumerate(media_context.media_paths, start=1)}


def _boris_native_media_info(
    session: ObservationSession,
    media_context: BorisNativeMediaContext,
    *,
    include_player_plot_display: bool = False,
) -> dict:
    media_paths = media_context.media_paths
    if not media_paths:
        return {'offset': {}}
    duration = _session_media_duration_value(session)
    fps = _session_frame_rate_value(session)
    media_info = {
        'length': dict.fromkeys(media_paths, duration),
        'fps': {path: fps for path in media_paths if fps},
        'hasVideo': {},
        'hasAudio': {},
        'offset': {str(index): 0.0 for index, _path in enumerate(media_paths, start=1)},
    }
    if fps and duration:
        media_info['frames'] = dict.fromkeys(media_paths, max(int(round(duration * fps)), 0))
    if include_player_plot_display and not media_context.is_image_observation:
        media_info['display'] = dict.fromkeys(media_paths, 'Nothing')
    for path in media_paths:
        media_kind = _media_kind_from_name(path)
        media_info['hasVideo'][path] = media_kind in {'video', 'image'}
        media_info['hasAudio'][path] = media_kind in {'audio', 'video'}
    return media_info


def _boris_native_event_rows(
    session: ObservationSession,
    media_context: BorisNativeMediaContext,
    *,
    include_frame_index: bool,
) -> list:
    rows = []
    image_paths = media_context.image_paths
    is_image_observation = media_context.is_image_observation
    events = (
        session.events.select_related('behavior')
        .prefetch_related('subjects', 'modifiers')
        .order_by('timestamp_seconds', 'pk')
    )
    for event in events:
        subject_names = [subject.name for subject in event.all_subjects_ordered] or ['']
        modifier_names = [
            modifier.name for modifier in event.modifiers.order_by('sort_order', 'name')
        ]
        modifier_token = '|'.join(modifier_names)
        for subject_name in subject_names:
            row = [
                float(event.timestamp_seconds),
                subject_name,
                event.behavior.name,
                modifier_token,
                event.comment,
            ]
            if is_image_observation:
                image_index = event.frame_index if event.frame_index is not None else ''
                image_path = ''
                if event.comment and _media_kind_from_name(event.comment) == 'image':
                    image_path = event.comment
                elif event.frame_index is not None and 0 <= event.frame_index < len(image_paths):
                    image_path = image_paths[event.frame_index]
                elif event.frame_index is not None and 1 <= event.frame_index <= len(image_paths):
                    image_path = image_paths[event.frame_index - 1]
                row.extend([image_index, image_path])
                rows.append(row)
                continue
            if (
                include_frame_index
                and session.session_kind == ObservationSession.KIND_MEDIA
                and event.frame_index is not None
            ):
                row.append(event.frame_index)
            rows.append(row)
    return rows


def _boris_native_observation(
    session: ObservationSession, *, profile_options: BorisNativeExportProfile
) -> dict:
    media_context = _boris_native_media_context(session)
    variable_values = {
        value.definition.label: value.value
        for value in session.variable_values.select_related('definition').all()
    }
    observation = {
        'date': session.recorded_at.isoformat(),
        'file': _boris_native_media_file_map(session, media_context),
        'type': (
            'LIVE'
            if session.session_kind == ObservationSession.KIND_LIVE
            else ('IMAGES' if media_context.is_image_observation else 'MEDIA')
        ),
        'visualize_spectrogram': False,
        'time offset': 0.0,
        'independent_variables': variable_values,
        'close_behaviors_between_videos': False,
        'events': _boris_native_event_rows(
            session,
            media_context,
            include_frame_index=profile_options.supports_timing_fields,
        ),
        'description': session.description,
        'media_info': _boris_native_media_info(
            session,
            media_context,
            include_player_plot_display=profile_options.supports_media_options,
        ),
    }
    if media_context.is_image_observation:
        observation['directories_list'] = _boris_native_image_directories(media_context)
    if profile_options.supports_timing_fields:
        observation['scan_sampling_time'] = 0
    if profile_options.supports_timing_fields:
        observation['observation time interval'] = [0, 0]
    if profile_options.supports_media_options:
        observation['visualize_waveform'] = False
        observation['start_from_current_time'] = False
    if profile_options.supports_media_options:
        observation['media_creation_date_as_offset'] = False
        observation['media_scan_sampling_duration'] = 0
        observation['image_display_duration'] = 1
    return observation


def build_native_boris_project_payload(
    project: Project, *, profile: str | int | None = '9', sessions=None
) -> dict:
    """Build a native BORIS .boris project payload for BORIS 7/8/9 export profiles."""
    profile_key = _normalize_boris_native_export_profile(profile)
    profile_options = BORIS_NATIVE_EXPORT_PROFILES[profile_key]
    if sessions is None:
        sessions = project.sessions.select_related('observer', 'video').prefetch_related(
            'events__behavior',
            'events__subjects',
            'events__modifiers',
            'variable_values__definition',
            'video_links__video',
        )
    observations = {
        session.title: _boris_native_observation(session, profile_options=profile_options)
        for session in sessions
    }
    payload = {
        'time_format': 'hh:mm:ss',
        'project_name': project.name,
        'project_date': project.created_at.isoformat(),
        'project_description': project.description,
        'project_format_version': BORIS_NATIVE_PROJECT_FORMAT_VERSION,
        'subjects_conf': _boris_native_subjects(project),
        'behaviors_conf': _boris_native_behaviors(project),
        'observations': observations,
        'behavioral_categories': list(
            project.categories.order_by('sort_order', 'name').values_list('name', flat=True)
        ),
        'independent_variables': _boris_native_independent_variables(project),
        'coding_map': {},
        'behaviors_coding_map': {},
        'converters': {},
    }
    if profile_options.supports_media_options:
        payload['behavioral_categories_config'] = _boris_native_category_config(project)
    return payload
