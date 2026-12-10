"""Normalize exchange-format values and recognize supported schema versions."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from tracker.models import ObservationEvent

from .constants import BORIS_LATEST_COMPATIBLE_VERSION
from .media import _media_title_from_path


def _token_lookup_map(queryset, *, include_keys: bool = True) -> dict[str, object]:
    lookup: dict[str, object] = {}
    for item in queryset:
        lookup[item.name.casefold()] = item
        if include_keys and getattr(item, 'key_binding', ''):
            lookup[str(item.key_binding).casefold()] = item
    return lookup


def _normalize_import_header(value: str) -> str:
    return re.sub(r'[^a-z0-9]+', '_', str(value or '').strip().casefold()).strip('_')


def _normalize_named_item(item, default_name: str | None = None, label_mode: bool = False) -> dict:
    """Return a normalized mapping for list/dict BORIS-like import items."""
    if isinstance(item, str):
        key = 'label' if label_mode else 'name'
        return {key: item}
    if not isinstance(item, dict):
        key = 'label' if label_mode else 'name'
        return {key: default_name or str(item)}
    normalized = dict(item)
    if label_mode:
        normalized.setdefault(
            'label', normalized.get('name') or normalized.get('code') or default_name or ''
        )
        normalized.setdefault('name', normalized['label'])
    else:
        normalized.setdefault(
            'name', normalized.get('label') or normalized.get('code') or default_name or ''
        )
        normalized.setdefault('label', normalized.get('name', ''))
    return normalized


def _coerce_named_items(value, *, label_mode: bool = False) -> list[dict]:
    """Accept either a list or a mapping keyed by names and normalize it to dict items."""
    items: list[dict] = []
    if isinstance(value, dict):
        for key, item in value.items():
            items.append(_normalize_named_item(item, default_name=str(key), label_mode=label_mode))
        return items
    if isinstance(value, list):
        for item in value:
            items.append(_normalize_named_item(item, label_mode=label_mode))
    return items


def _coerce_object_rows(value) -> list[dict]:
    """Accept either a list or mapping of object rows and normalize to dict list."""
    if isinstance(value, dict):
        rows: list[dict] = []
        for key, item in value.items():
            if isinstance(item, dict):
                normalized = dict(item)
                normalized.setdefault('id', str(key))
                rows.append(normalized)
        return rows
    if isinstance(value, list):
        return [dict(item) for item in value if isinstance(item, dict)]
    return []


def _coerce_name_list(value) -> list[str]:
    """Convert list/dict/string inputs into a flat list of names for imports."""
    if value is None:
        return []
    if isinstance(value, dict):
        if all(isinstance(item, dict) for item in value.values()):
            results = []
            for key, item in value.items():
                normalized = _normalize_named_item(item, default_name=str(key))
                results.append(normalized.get('name') or normalized.get('label') or str(key))
            return [item for item in results if item]
        return [str(key) for key, item in value.items() if item]
    if isinstance(value, list):
        results = []
        for item in value:
            if isinstance(item, dict):
                normalized = _normalize_named_item(item)
                results.append(normalized.get('name') or normalized.get('label') or '')
            else:
                results.append(str(item))
        return [item for item in results if item]
    if isinstance(value, str):
        return [part.strip() for part in re.split(r'[|,;]', value) if part.strip()]
    return [str(value)]


def _native_boris_media_entries(item: dict) -> list[dict[str, str]]:
    media_file = item.get('file')
    paths: list[tuple[str, str]] = []
    if isinstance(media_file, dict):
        for player in sorted(media_file, key=str):
            for path in _coerce_name_list(media_file.get(player)):
                paths.append((str(player), path))
    elif isinstance(media_file, list):
        paths.extend(('1', path) for path in _coerce_name_list(media_file))
    elif isinstance(media_file, str):
        paths.append(('1', media_file))
    for path in _coerce_name_list(item.get('media_paths') or item.get('image_paths')):
        paths.append(('1', path))
    for path in _coerce_name_list(item.get('directories_list')):
        paths.append(('1', path))
    entries = []
    seen = set()
    for player, path in paths:
        normalized_path = str(path).strip().replace('\\', '/')
        if not normalized_path or normalized_path in seen:
            continue
        seen.add(normalized_path)
        entries.append(
            {
                'player': player,
                'path': normalized_path,
                'title': _media_title_from_path(normalized_path),
            }
        )
    return entries


def _extract_observation_entries(payload: dict) -> list[dict]:
    """Extract project session/observation payloads from multiple BORIS-like shapes."""
    candidates = payload.get('sessions')
    if candidates is None:
        candidates = payload.get('observations')
    if candidates is None:
        candidates = payload.get('observation')
    if candidates is None:
        return []
    if isinstance(candidates, dict):
        rows = []
        for key, item in candidates.items():
            normalized = dict(item) if isinstance(item, dict) else {'title': str(key)}
            normalized.setdefault('title', normalized.get('description') or str(key))
            rows.append(normalized)
        return rows
    if isinstance(candidates, list):
        return [item for item in candidates if isinstance(item, dict)]
    return []


def _resolve_behavior_name(item: dict) -> str:
    return (
        item.get('behavior')
        or item.get('code')
        or item.get('behavior_code')
        or item.get('event')
        or ''
    )


def _schema_matches(value: str | None, pattern: str) -> bool:
    return bool(value and re.fullmatch(pattern, value))


SUPPORTED_SCHEMA_MATRIX = {
    'session_exact': ['pybehaviorlog-v6-session'],
    'session_patterns': [
        r'cowlog-django-v\d+-session',
        r'pybehaviorlog-0(?:\.\d+)*-session',
        r'cowlog-results-v\d+',
        r'boris-tabular-(?:csv|tsv|xlsx)-v\d+',
        r'boris-tabular-spreadsheet-v\d+',
        r'boris-tabular-aggregated-v\d+',
    ],
    'observation_patterns': [r'boris-observation-v\d+'],
    'project_patterns': [r'boris-project-v\d+', r'pybehaviorlog-0(?:\.\d+)*-bundle'],
    'native_project_signatures': ['project_format_version', 'subjects_conf', 'behaviors_conf'],
    'ethogram_patterns': [
        r'cowlog-django-v\d+-ethogram',
        r'pybehaviorlog-0(?:\.\d+)*-ethogram',
        r'boris-project-v\d+',
        r'boris-observation-v\d+',
    ],
}


EXTENSION_PROFILE = {
    'profile_version': '1.0',
    'extensions': {
        'cowlog_metadata_headers': '1.0',
        'cowlog_metadata_annotations': '1.0',
        'cowlog_export_observer_fps': '1.0',
        'boris_observation_merge_notes': '1.0',
        'schema_regex_families': '1.0',
        'native_boris_project_import': BORIS_LATEST_COMPATIBLE_VERSION,
        'native_boris_project_export_profiles': '7,8,9',
        'boris_tabular_events_export': BORIS_LATEST_COMPATIBLE_VERSION,
        'boris_aggregated_events_export': BORIS_LATEST_COMPATIBLE_VERSION,
        'feral_json_export': BORIS_LATEST_COMPATIBLE_VERSION,
        'textgrid_texttier_points': BORIS_LATEST_COMPATIBLE_VERSION,
    },
}


def _is_supported_session_schema(value: str | None) -> bool:
    return bool(
        value in SUPPORTED_SCHEMA_MATRIX['session_exact']
        or any(
            _schema_matches(value, pattern)
            for pattern in SUPPORTED_SCHEMA_MATRIX['session_patterns']
        )
    )


def _is_supported_observation_schema(value: str | None) -> bool:
    return any(
        _schema_matches(value, pattern)
        for pattern in SUPPORTED_SCHEMA_MATRIX['observation_patterns']
    )


def _is_supported_project_schema(value: str | None) -> bool:
    return any(
        _schema_matches(value, pattern) for pattern in SUPPORTED_SCHEMA_MATRIX['project_patterns']
    )


def _is_supported_ethogram_schema(value: str | None) -> bool:
    return any(
        _schema_matches(value, pattern) for pattern in SUPPORTED_SCHEMA_MATRIX['ethogram_patterns']
    )


def _resolve_event_kind_token(value: object) -> str | None:
    token = str(value or '').strip().lower().replace('_', ' ')
    mapping = {
        'point': ObservationEvent.KIND_POINT,
        'p': ObservationEvent.KIND_POINT,
        '.': ObservationEvent.KIND_POINT,
        '0': ObservationEvent.KIND_POINT,
        'instant': ObservationEvent.KIND_POINT,
        'start': ObservationEvent.KIND_START,
        's': ObservationEvent.KIND_START,
        '+': ObservationEvent.KIND_START,
        '1': ObservationEvent.KIND_START,
        'state start': ObservationEvent.KIND_START,
        'begin': ObservationEvent.KIND_START,
        'on': ObservationEvent.KIND_START,
        'stop': ObservationEvent.KIND_STOP,
        '-': ObservationEvent.KIND_STOP,
        '2': ObservationEvent.KIND_STOP,
        'state stop': ObservationEvent.KIND_STOP,
        'end': ObservationEvent.KIND_STOP,
        'off': ObservationEvent.KIND_STOP,
    }
    return mapping.get(token)


def _extract_media_labels(item: dict) -> list[str]:
    labels = []
    for key in (
        'synced_videos',
        'media_files',
        'media',
        'media_paths',
        'image_paths',
        'pictures',
        'frames',
    ):
        labels.extend(_coerce_name_list(item.get(key)))
    if item.get('file') is not None:
        for media_entry in _native_boris_media_entries(item):
            labels.append(media_entry['title'])
    primary = (
        item.get('primary_video')
        or item.get('primary_media_path')
        or item.get('media_file')
        or item.get('media_path')
    )
    if primary:
        labels.insert(0, _media_title_from_path(str(primary)))
    seen = set()
    results = []
    for label in labels:
        label_text = str(label).strip().replace('\\', '/')
        if label_text and label_text not in seen:
            seen.add(label_text)
            results.append(label_text)
    return results


def _extract_media_import_entries(item: dict) -> list[dict[str, str]]:
    entries = _native_boris_media_entries(item)
    if not entries:
        paths = _coerce_name_list(item.get('media_paths') or item.get('image_paths'))
        entries = [
            {'player': '1', 'path': str(path), 'title': _media_title_from_path(str(path))}
            for path in paths
        ]
    primary = item.get('primary_media_path') or item.get('media_path')
    if primary:
        primary_path = str(primary).strip().replace('\\', '/')
        primary_title = item.get('primary_video') or _media_title_from_path(primary_path)
        entries.insert(0, {'player': '1', 'path': primary_path, 'title': str(primary_title)})
    seen = set()
    unique_entries = []
    for entry in entries:
        title = _media_title_from_path(entry.get('title') or entry.get('path'))
        path = str(entry.get('path') or title).strip().replace('\\', '/')
        key = (title, path)
        if title and key not in seen:
            seen.add(key)
            unique_entries.append(
                {'player': entry.get('player', '1'), 'title': title, 'path': path}
            )
    return unique_entries


@dataclass
class ParsedObservation:
    """Collect parsed rows, diagnostics and the count of accepted source lines."""

    strict: bool
    events: list = field(default_factory=list)
    annotations: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    line_count: int = 0

    def warn_or_raise(self, message):
        """Keep a diagnostic in lenient mode or stop a strict import."""
        if self.strict:
            raise ValueError(message)
        self.warnings.append(message)

    def result(self, schema):
        """Build the exchange payload and its companion import report."""
        return (
            {'schema': schema, 'events': self.events, 'annotations': self.annotations},
            {
                'detected_format': schema,
                'line_count': self.line_count,
                'event_count': len(self.events),
                'annotation_count': len(self.annotations),
                'warnings': self.warnings,
            },
        )
