"""Interpret BORIS and PyBehaviorLog tabular observation rows."""

from __future__ import annotations

from django.utils.translation import gettext as _

from tracker.models import Behavior, ObservationEvent, ObservationSession

from .import_values import (
    _coerce_name_list,
    _normalize_import_header,
    _resolve_event_kind_token,
    _token_lookup_map,
)
from .timecodes import (
    _decimal,
)


def parse_tabular_session_rows(
    session: ObservationSession,
    rows: list[dict[str, object]],
    *,
    source_format: str,
    strict: bool = False,
) -> tuple[dict, dict]:
    """Parse CSV/TSV/XLSX rows with BORIS-like columns into a session payload."""
    behavior_lookup = _token_lookup_map(session.project.behaviors.all())
    modifier_lookup = _token_lookup_map(session.project.modifiers.all())
    warnings: list[str] = []
    events: list[dict] = []
    annotations: list[dict] = []
    line_count = 0
    for index, raw_row in enumerate(rows, start=2):
        row = {_normalize_import_header(key): value for key, value in raw_row.items()}
        behavior_token, time_token, frame_rate_token, stop_token, duration_token = (
            _tabular_time_and_behavior(row)
        )
        note_token = row.get('annotation') or row.get('note') or row.get('text')
        if (
            behavior_token in {None, ''}
            and note_token not in {None, ''}
            and time_token not in {None, ''}
        ):
            note_time_decimal = _decimal(time_token, default='NaN', frame_rate=frame_rate_token)
            if note_time_decimal.is_nan():
                continue
            note_time = float(note_time_decimal)
            annotations.append(
                {
                    'time': note_time,
                    'title': str(row.get('title') or 'Imported note'),
                    'note': str(note_token),
                    'color': '#f59e0b',
                }
            )
            continue
        if time_token in {None, ''} or behavior_token in {None, ''}:
            continue
        timestamp_decimal = _decimal(time_token, default='NaN', frame_rate=frame_rate_token)
        if timestamp_decimal.is_nan():
            message = _('Row %(row)s: invalid time value “%(value)s”.') % {
                'row': index,
                'value': time_token,
            }
            if strict:
                raise ValueError(message)
            warnings.append(message)
            continue
        timestamp, stop_seconds = _tabular_stop_time(
            timestamp_decimal, stop_token, frame_rate_token, duration_token
        )
        behavior = behavior_lookup.get(str(behavior_token).casefold())
        if behavior is None:
            message = _('Row %(row)s: unknown behavior token “%(token)s”.') % {
                'row': index,
                'token': behavior_token,
            }
            if strict:
                raise ValueError(message)
            warnings.append(message)
            continue
        line_count += 1
        _append_tabular_events(row, behavior, modifier_lookup, timestamp, stop_seconds, events)
    payload = {
        'schema': source_format,
        'events': events,
        'annotations': annotations,
    }
    report = {
        'detected_format': source_format,
        'line_count': line_count,
        'event_count': len(events),
        'annotation_count': len(annotations),
        'warnings': warnings,
    }
    return payload, report


def _append_tabular_events(row, behavior, modifier_lookup, timestamp, stop_seconds, events):
    explicit_kind = _resolve_event_kind_token(
        str(
            row.get('event_kind')
            or row.get('type')
            or row.get('kind')
            or row.get('status')
            or row.get('behavior_type')
            or row.get('behavioral_type')
            or ''
        )
    )
    if behavior.mode == Behavior.MODE_POINT:
        event_kind = ObservationEvent.KIND_POINT
    else:
        event_kind = explicit_kind or ObservationEvent.KIND_START
    normalized_modifiers = _tabular_modifiers(row, modifier_lookup)
    subjects = _tabular_subjects(row)
    frame_index = _tabular_frame_index(row)
    comment = str(
        row.get('comment')
        or row.get('comment_start')
        or row.get('comment_stop')
        or row.get('remarks')
        or row.get('remark')
        or row.get('details')
        or row.get('image_path')
        or row.get('frame_file')
        or ''
    )
    base_event = {
        'time': timestamp,
        'behavior': behavior.name,
        'event_kind': event_kind,
        'modifiers': list(dict.fromkeys(normalized_modifiers)),
        'subjects': subjects,
        'comment': comment,
        'frame_index': frame_index,
    }
    if (
        behavior.mode == Behavior.MODE_STATE
        and stop_seconds is not None
        and stop_seconds >= timestamp
    ):
        events.append(base_event | {'event_kind': ObservationEvent.KIND_START})
        events.append(base_event | {'time': stop_seconds, 'event_kind': ObservationEvent.KIND_STOP})
    else:
        events.append(base_event)


def _tabular_frame_index(row):
    frame_index = row.get('frame_index') or row.get('frame') or row.get('frame_number') or None
    try:
        frame_index = int(frame_index) if frame_index not in {None, ''} else None
    except (TypeError, ValueError):
        frame_index = None
    return frame_index


def _tabular_subjects(row):
    subject_tokens = []
    for key, value in row.items():
        if key.startswith('subject') and value not in {None, ''}:
            subject_tokens.extend(_coerce_name_list(value))
    if row.get('subject_name') not in {None, ''}:
        subject_tokens.extend(_coerce_name_list(row.get('subject_name')))
    subjects = list(dict.fromkeys(subject_tokens))
    return subjects


def _tabular_modifiers(row, modifier_lookup):
    modifier_tokens = []
    for key, value in row.items():
        if key.startswith('modifier') and value not in {None, ''}:
            modifier_tokens.extend(_coerce_name_list(value))
    modifier_tokens.extend(_coerce_name_list(row.get('modifiers') or row.get('modifier')))
    normalized_modifiers = []
    for token in modifier_tokens:
        modifier = modifier_lookup.get(str(token).casefold())
        normalized_modifiers.append(modifier.name if modifier is not None else str(token))
    return normalized_modifiers


def _tabular_stop_time(timestamp_decimal, stop_token, frame_rate_token, duration_token):
    timestamp = float(timestamp_decimal)
    stop_seconds = None
    if stop_token not in {None, ''}:
        stop_seconds_decimal = _decimal(stop_token, default='NaN', frame_rate=frame_rate_token)
        stop_seconds = None if stop_seconds_decimal.is_nan() else float(stop_seconds_decimal)
    elif duration_token not in {None, ''}:
        duration_decimal = _decimal(duration_token, default='NaN', frame_rate=frame_rate_token)
        if not duration_decimal.is_nan() and duration_decimal >= 0:
            stop_seconds = float(timestamp_decimal + duration_decimal)
    return timestamp, stop_seconds


def _tabular_time_and_behavior(row):
    time_token = (
        row.get('time')
        or row.get('time_s')
        or row.get('timestamp_seconds')
        or row.get('timestamp')
        or row.get('start')
        or row.get('start_s')
        or row.get('start_time')
        or row.get('elapsed_time')
        or row.get('media_time')
    )
    stop_token = (
        row.get('stop')
        or row.get('stop_s')
        or row.get('end')
        or row.get('end_s')
        or row.get('stop_time')
        or row.get('end_time')
    )
    duration_token = (
        row.get('duration')
        or row.get('duration_s')
        or row.get('duration_seconds')
        or row.get('delta')
    )
    frame_rate_token = (
        row.get('fps') or row.get('fps_frame_s') or row.get('frame_rate') or row.get('framerate')
    )
    behavior_token = (
        row.get('behavior')
        or row.get('code')
        or row.get('behavior_code')
        or row.get('event')
        or row.get('behavior_name')
    )
    return behavior_token, time_token, frame_rate_token, stop_token, duration_token
