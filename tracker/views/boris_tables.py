"""Produce BORIS event tables and FERAL session documents."""

from __future__ import annotations

from tracker.models import Behavior, ObservationEvent, ObservationSession

from .constants import (
    BORIS_LATEST_COMPATIBLE_VERSION,
    NO_FOCAL_SUBJECT_LABEL,
)
from .intervals import (
    _build_event_interval_rows,
    _format_seconds_token,
)
from .media import (
    _media_title_from_path,
    _relative_media_path,
)
from .media_fields import (
    _boris_media_source_fields,
    _session_frame_rate_value,
    _session_media_duration_value,
    _session_source_label,
)
from .timecodes import (
    _session_duration,
)


def build_boris_tabular_event_rows(session: ObservationSession) -> tuple[list[str], list[list]]:
    """Build a BORIS 9.x-style tabular event export with one row per coded event."""
    ordered_events = list(
        session.events.select_related('behavior', 'behavior__category')
        .prefetch_related('subjects', 'modifiers')
        .order_by('timestamp_seconds', 'pk')
    )
    max_modifiers = max(
        (event.modifiers.count() for event in ordered_events),
        default=0,
    )
    variable_definitions, common, event_media_name = _tabular_observation_fields(session)
    headers = [
        'Observation id',
        'Observation date',
        'Description',
        'Observation duration',
        'Observation type',
        'Source',
        'Time offset (s)',
        'Media duration (s)',
        'FPS',
        *[definition.label for definition in variable_definitions],
        'Subject',
        'Behavior',
        'Behavioral category',
        *[f'Modifier #{index}' for index in range(1, max_modifiers + 1)],
        'Behavior type',
        'Time',
        'Media file name',
        'Image index',
        'Image file path',
        'Comment',
    ]
    rows = _boris_event_rows(ordered_events, max_modifiers, session, common, event_media_name)
    return headers, rows


def _boris_event_rows(ordered_events, max_modifiers, session, common, event_media_name):
    rows = []
    status_map = {
        ObservationEvent.KIND_POINT: 'POINT',
        ObservationEvent.KIND_START: 'START',
        ObservationEvent.KIND_STOP: 'STOP',
    }
    for event in ordered_events:
        subjects = [subject.name for subject in event.all_subjects_ordered] or ['']
        modifiers = [modifier.name for modifier in event.modifiers.order_by('sort_order', 'name')]
        modifier_values = modifiers + [''] * (max_modifiers - len(modifiers))
        frame_index = (
            event.frame_index
            if event.frame_index is not None
            and session.session_kind == ObservationSession.KIND_MEDIA
            else 'NA'
        )
        image_path = 'NA'
        for subject in subjects:
            rows.append(
                [
                    *common,
                    subject,
                    event.behavior.name,
                    event.behavior.category.name if event.behavior.category else '',
                    *modifier_values,
                    status_map.get(event.event_kind, 'POINT'),
                    _format_seconds_token(event.timestamp_seconds),
                    event_media_name,
                    frame_index,
                    image_path,
                    event.comment.replace('\n', ' '),
                ]
            )
    return rows


def _tabular_observation_fields(session):
    variable_definitions = list(
        session.project.variable_definitions.order_by('sort_order', 'label')
    )
    variable_values = {
        value.definition_id: value.value
        for value in session.variable_values.select_related('definition').all()
    }
    source, media_durations, fps, event_media_name = _boris_media_source_fields(session)
    observation_type = (
        'Live observation'
        if session.session_kind == ObservationSession.KIND_LIVE
        else 'Media file(s)'
    )
    common = [
        session.title,
        session.recorded_at.isoformat().replace('T', ' '),
        session.description.replace('\n', ' '),
        _format_seconds_token(_session_duration(session)),
        observation_type,
        source,
        '0',
        media_durations,
        fps,
        *[variable_values.get(definition.id, '') for definition in variable_definitions],
    ]
    return variable_definitions, common, event_media_name


def build_boris_aggregated_event_rows(session: ObservationSession) -> tuple[list[str], list[list]]:
    """Build a BORIS 9.x-style aggregated events table used by analysis plugins."""
    interval_rows = _build_event_interval_rows(session)
    max_modifiers = max((len(row['modifiers']) for row in interval_rows), default=0)
    variable_definitions = list(
        session.project.variable_definitions.order_by('sort_order', 'label')
    )
    variable_values = {
        value.definition_id: value.value
        for value in session.variable_values.select_related('definition').all()
    }
    headers = [
        'Observation id',
        'Observation date',
        'Description',
        'Observation type',
        'Source',
        'Time offset (s)',
        'Coding duration',
        'Media duration (s)',
        'FPS (frame/s)',
        *[definition.label for definition in variable_definitions],
        'Subject',
        'Observation duration by subject by observation',
        'Behavior',
        'Behavioral category',
        *[f'Modifier #{index}' for index in range(1, max_modifiers + 1)],
        'Behavior type',
        'Start (s)',
        'Stop (s)',
        'Duration (s)',
        'Media file name',
        'Image index start',
        'Image index stop',
        'Image file path start',
        'Image file path stop',
        'Comment start',
        'Comment stop',
    ]
    common, media_name = _aggregated_observation_fields(
        session, variable_values, variable_definitions
    )
    output_rows: list[list] = []
    for row in interval_rows:
        subjects = row['subjects'] or [NO_FOCAL_SUBJECT_LABEL]
        for subject in subjects:
            modifier_values = row['modifiers'] + [''] * (max_modifiers - len(row['modifiers']))
            is_point = row['mode'] == Behavior.MODE_POINT
            frame_index = row.get('frame_index') or ''
            output_rows.append(
                [
                    *common,
                    subject,
                    round(float(_session_duration(session)), 3),
                    row['behavior'],
                    row['category'],
                    *modifier_values,
                    'POINT' if is_point else 'STATE',
                    _format_seconds_token(row['start_seconds']),
                    _format_seconds_token(row['end_seconds']),
                    'NA' if is_point else _format_seconds_token(row['duration_seconds']),
                    media_name,
                    frame_index,
                    frame_index,
                    '',
                    '',
                    row['comment'],
                    '',
                ]
            )
    return headers, output_rows


def _aggregated_observation_fields(session, variable_values, variable_definitions):
    duration = _session_media_duration_value(session)
    fps = _session_frame_rate_value(session)
    media_name = (
        session.primary_label if session.session_kind == ObservationSession.KIND_MEDIA else ''
    )
    common = [
        session.title,
        session.recorded_at.isoformat(),
        session.description,
        'MEDIA' if session.session_kind == ObservationSession.KIND_MEDIA else 'LIVE',
        _session_source_label(session),
        '0',
        round(float(_session_duration(session)), 3),
        round(duration, 3) if duration else '',
        round(fps, 6) if fps else '',
        *[variable_values.get(definition.id, '') for definition in variable_definitions],
    ]
    return common, media_name


def build_feral_payload(session: ObservationSession) -> dict:
    """Build a FERAL-compatible per-frame label payload from a PyBehaviorLog session."""
    behavior_to_index, class_names = _feral_classes(session)
    fps = _session_frame_rate_value(session)
    duration = _session_media_duration_value(session)
    video_name = _media_title_from_path(
        _relative_media_path(session.video) or session.primary_label
    )
    warnings = []
    labels: dict[str, list[int]] = {}
    if not fps or fps <= 0:
        warnings.append('Missing FPS; FERAL frame labels were not generated.')
    elif not duration or duration <= 0:
        warnings.append('Missing duration; FERAL frame labels were not generated.')
    else:
        labels[video_name or f'session_{session.pk}'] = _map_feral_frames(
            duration, fps, session, warnings, behavior_to_index
        )
    return {
        'is_multilabel': False,
        'class_names': class_names,
        'splits': {
            'train': list(labels.keys()),
            'val': [],
            'test': [],
            'inference': [],
        },
        'labels': labels,
        'metadata': {
            'source': 'PyBehaviorLog',
            'boris_compatibility_target': BORIS_LATEST_COMPATIBLE_VERSION,
            'session': session.title,
            'fps': fps,
            'duration_seconds': duration,
        },
        'warnings': warnings,
    }


def _map_feral_frames(duration, fps, session, warnings, behavior_to_index):
    frame_count = max(int(round(duration * fps)), 1)
    frame_labels = [0] * frame_count
    intervals = _build_event_interval_rows(session)
    for frame_index in range(frame_count):
        time_seconds = frame_index / fps
        active = [
            row
            for row in intervals
            if (
                row['mode'] == Behavior.MODE_STATE
                and row['start_seconds'] <= time_seconds <= row['end_seconds']
            )
            or (
                row['mode'] == Behavior.MODE_POINT
                and int(round(row['start_seconds'] * fps)) == frame_index
            )
        ]
        if len(active) > 1:
            warnings.append(
                f'Overlapping behaviors at frame {frame_index}; first behavior was used.'
            )
        if active:
            frame_labels[frame_index] = behavior_to_index.get(active[0]['behavior'], 0)
    return frame_labels


def _feral_classes(session):
    behaviors = list(session.project.behaviors.order_by('sort_order', 'name'))
    class_names = {'0': 'other'}
    behavior_to_index = {}
    for index, behavior in enumerate(behaviors, start=1):
        class_names[str(index)] = behavior.name
        behavior_to_index[behavior.name] = index
    return behavior_to_index, class_names
