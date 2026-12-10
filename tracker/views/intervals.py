"""Export event intervals, binary sampling tables and Praat TextGrids."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from tracker.models import Behavior, ObservationEvent, ObservationSession

from .constants import (
    ALL_SUBJECTS_LABEL,
    NO_FOCAL_SUBJECT_LABEL,
)
from .timecodes import (
    _decimal,
    _session_duration,
)


def _format_seconds_token(value: str | float | Decimal) -> str:
    """Return a stable second token for interoperability exports."""
    decimal_value = _decimal(value, default='0').quantize(Decimal('0.001'))
    token = format(decimal_value, 'f')
    return token.rstrip('0').rstrip('.') or '0'


def _build_event_interval_rows(session: ObservationSession) -> list[dict]:
    """Return normalized interval/point rows used by interoperability exports."""
    rows: list[dict] = []
    open_states: dict[tuple[int, str], dict] = {}
    end_time = _session_duration(session)
    ordered_events = list(
        session.events.select_related('behavior', 'behavior__category')
        .prefetch_related('subjects', 'subjects__groups', 'modifiers')
        .order_by('timestamp_seconds', 'pk')
    )
    for event in ordered_events:
        subjects = [subject.name for subject in event.all_subjects_ordered] or [ALL_SUBJECTS_LABEL]
        modifiers = [modifier.name for modifier in event.modifiers.order_by('sort_order', 'name')]
        base = {
            'event_id': event.id,
            'behavior': event.behavior.name,
            'category': event.behavior.category.name if event.behavior.category else '',
            'mode': event.behavior.mode,
            'subjects': subjects,
            'modifiers': modifiers,
            'comment': event.comment,
            'frame_index': event.frame_index,
        }
        if (
            event.event_kind == ObservationEvent.KIND_POINT
            or event.behavior.mode == Behavior.MODE_POINT
        ):
            rows.append(
                {
                    **base,
                    'event_kind': ObservationEvent.KIND_POINT,
                    'start_seconds': float(event.timestamp_seconds),
                    'end_seconds': float(event.timestamp_seconds),
                    'duration_seconds': 0.0,
                    'open': False,
                }
            )
            continue
        subject_key = '|'.join(subjects)
        state_key = (event.behavior_id, subject_key)
        if event.event_kind == ObservationEvent.KIND_START:
            open_states[state_key] = {
                **base,
                'start_seconds': float(event.timestamp_seconds),
                'start_event_id': event.id,
            }
            continue
        active = open_states.pop(state_key, None)
        if active is None:
            rows.append(
                {
                    **base,
                    'event_kind': ObservationEvent.KIND_STOP,
                    'start_seconds': float(event.timestamp_seconds),
                    'end_seconds': float(event.timestamp_seconds),
                    'duration_seconds': 0.0,
                    'open': False,
                }
            )
            continue
        rows.append(
            {
                **base,
                'event_kind': ObservationEvent.KIND_START,
                'start_seconds': active['start_seconds'],
                'end_seconds': float(event.timestamp_seconds),
                'duration_seconds': round(
                    float(event.timestamp_seconds) - active['start_seconds'], 3
                ),
                'open': False,
                'start_event_id': active['start_event_id'],
                'stop_event_id': event.id,
            }
        )
    for active in open_states.values():
        rows.append(
            {
                **active,
                'event_kind': ObservationEvent.KIND_START,
                'end_seconds': float(end_time),
                'duration_seconds': round(float(end_time) - active['start_seconds'], 3),
                'open': True,
                'stop_event_id': None,
            }
        )
    rows.sort(
        key=lambda item: (item['start_seconds'], item['behavior'], ','.join(item['subjects']))
    )
    return rows


def build_behavioral_sequences_text(session: ObservationSession, separator: str = '|') -> str:
    """Export a BORIS-style behavioral sequence text grouped by subject."""
    subject_map: dict[str, list[str]] = defaultdict(list)
    for row in _build_event_interval_rows(session):
        for subject in row['subjects'] or [ALL_SUBJECTS_LABEL]:
            subject_map[subject].append(row['behavior'])
    lines = [f'# observation id: {session.title}', f'# project: {session.project.name}', '']
    if not subject_map:
        lines.append('No coded events')
    else:
        for subject in sorted(subject_map):
            lines.append(f'{subject}:')
            lines.append(separator.join(subject_map[subject]))
            lines.append('')
    return '\\n'.join(lines).rstrip() + '\\n'


def _textgrid_safe(value: str) -> str:
    return str(value or '').replace('"', "'")


def _textgrid_row_label(row: dict) -> str:
    label = row['behavior']
    if row['modifiers']:
        label = f'{label} [{"|".join(row["modifiers"])}]'
    return _textgrid_safe(label)


def _assign_textgrid_lanes(rows: list[dict]) -> list[list[dict]]:
    lanes: list[list[dict]] = []
    lane_ends: list[float] = []
    for row in sorted(rows, key=lambda item: (item['start_seconds'], item['end_seconds'])):
        placed = False
        for index, lane_end in enumerate(lane_ends):
            if row['start_seconds'] >= lane_end:
                lanes[index].append(row)
                lane_ends[index] = max(lane_end, row['end_seconds'])
                placed = True
                break
        if not placed:
            lanes.append([row])
            lane_ends.append(row['end_seconds'])
    return lanes


def build_textgrid_text(session: ObservationSession) -> str:
    """Export a BORIS 9.x-compatible Praat TextGrid from observation rows."""
    rows = _build_event_interval_rows(session)
    end_time = max(
        float(_session_duration(session)),
        max((row['end_seconds'] for row in rows), default=0.0),
    )
    tier_specs: list[dict] = []
    _textgrid_tiers(rows, tier_specs)

    lines = [
        'File type = "ooTextFile"',
        'Object class = "TextGrid"',
        '',
        'xmin = 0',
        f'xmax = {_format_seconds_token(end_time)}',
        'tiers? <exists>',
        f'size = {len(tier_specs)}',
        'item []:',
    ]
    for index, tier in enumerate(tier_specs, start=1):
        lines.extend(
            [
                f'    item [{index}]:',
                f'        class = "{tier["kind"]}"',
                f'        name = "{tier["name"]}"',
                '        xmin = 0',
                f'        xmax = {_format_seconds_token(end_time)}',
            ]
        )
        if tier['kind'] == 'TextTier':
            points = tier['points']
            lines.append(f'        points: size = {len(points)}')
            for point_index, point in enumerate(points, start=1):
                lines.extend(
                    [
                        f'        points [{point_index}]:',
                        f'            number = {_format_seconds_token(point["start_seconds"])}',
                        f'            mark = "{_textgrid_row_label(point)}"',
                    ]
                )
            continue
        intervals = tier['intervals']
        lines.append(f'        intervals: size = {len(intervals)}')
        for interval_index, interval in enumerate(intervals, start=1):
            start = interval['start_seconds']
            stop = max(interval['end_seconds'], start)
            if stop == start:
                stop = round(start + 0.001, 3)
            lines.extend(
                [
                    f'        intervals [{interval_index}]:',
                    f'            xmin = {_format_seconds_token(start)}',
                    f'            xmax = {_format_seconds_token(stop)}',
                    f'            text = "{_textgrid_row_label(interval)}"',
                ]
            )
    return '\n'.join(lines) + '\n'


def _textgrid_tiers(rows, tier_specs):
    grouped: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for row in rows:
        for subject in row['subjects'] or [NO_FOCAL_SUBJECT_LABEL]:
            tier_type = 'point' if row['mode'] == Behavior.MODE_POINT else 'interval'
            grouped[(subject, row['behavior'], tier_type)].append(row)

    for (subject, behavior, tier_type), grouped_rows in sorted(grouped.items()):
        base_name = _textgrid_safe(f'{subject}_{behavior}')
        if tier_type == 'point':
            tier_specs.append(
                {
                    'kind': 'TextTier',
                    'name': base_name,
                    'points': sorted(grouped_rows, key=lambda item: item['start_seconds']),
                }
            )
            continue
        for lane_index, lane_rows in enumerate(_assign_textgrid_lanes(grouped_rows), start=1):
            name = base_name if lane_index == 1 else f'{base_name}_{lane_index}'
            tier_specs.append({'kind': 'IntervalTier', 'name': name, 'intervals': lane_rows})


def build_binary_table_rows(
    session: ObservationSession, step_seconds: float = 1.0
) -> list[list[str | int]]:
    """Export a BORIS-style binary table with one column per behavior."""
    step = max(float(step_seconds), 0.1)
    duration = float(_session_duration(session))
    behaviors = list(session.project.behaviors.order_by('sort_order', 'name'))
    intervals = _build_event_interval_rows(session)
    state_rows = [row for row in intervals if row['mode'] == Behavior.MODE_STATE]
    point_rows = [row for row in intervals if row['mode'] == Behavior.MODE_POINT]
    rows: list[list[str | int]] = []
    time_value = 0.0
    while time_value <= duration + 1e-9:
        line: list[str | int] = [_format_seconds_token(time_value)]
        for behavior in behaviors:
            active = 0
            for row in state_rows:
                if (
                    row['behavior'] == behavior.name
                    and row['start_seconds'] <= time_value < row['end_seconds'] + 1e-9
                ):
                    active = 1
                    break
            if not active:
                for row in point_rows:
                    if (
                        row['behavior'] == behavior.name
                        and time_value <= row['start_seconds'] < time_value + step
                    ):
                        active = 1
                        break
            line.append(active)
        rows.append(line)
        time_value = round(time_value + step, 6)
    return rows
