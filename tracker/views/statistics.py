"""Session statistics, state intervals and timeline aggregates."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from tracker.models import Behavior, ObservationEvent, ObservationSession

from .timecodes import _session_duration


def compute_state_status(session: ObservationSession) -> dict[int, bool]:
    """Track the active state behaviors at the end of the session."""
    state_map: dict[int, bool] = {}
    state_behaviors = {
        behavior.id for behavior in session.project.behaviors.filter(mode=Behavior.MODE_STATE)
    }
    for behavior_id in state_behaviors:
        state_map[behavior_id] = False

    event_qs = (
        ObservationEvent.objects.filter(session=session)
        .select_related('behavior')
        .order_by('timestamp_seconds', 'pk')
    )
    for event in event_qs:
        if event.behavior.mode != Behavior.MODE_STATE:
            continue
        if event.event_kind == ObservationEvent.KIND_START:
            state_map[event.behavior_id] = True
        elif event.event_kind == ObservationEvent.KIND_STOP:
            state_map[event.behavior_id] = False
    return state_map


def build_statistics(
    session: ObservationSession, duration_hint: str | float | Decimal | None = None
) -> dict:
    """Summarize event counts and state durations for an observation."""
    end_time = _session_duration(session, duration_hint)
    behaviors = list(
        session.project.behaviors.select_related('category').order_by('sort_order', 'name')
    )
    events = list(session.events.all())
    stats: dict[int, dict] = {}
    open_states: dict[int, Decimal | None] = {}

    for behavior in behaviors:
        stats[behavior.id] = {
            'behavior_id': behavior.id,
            'name': behavior.name,
            'category': behavior.category.name if behavior.category else '',
            'mode': behavior.mode,
            'color': behavior.color,
            'point_count': 0,
            'start_count': 0,
            'stop_count': 0,
            'segment_count': 0,
            'total_duration_seconds': Decimal('0'),
            'occupancy_percent': 0.0,
            'is_open': False,
        }
        open_states[behavior.id] = None

    for event in events:
        item = stats[event.behavior_id]
        if event.event_kind == ObservationEvent.KIND_POINT:
            item['point_count'] += 1
            continue
        if event.event_kind == ObservationEvent.KIND_START:
            item['start_count'] += 1
            open_states[event.behavior_id] = event.timestamp_seconds
            item['is_open'] = True
            continue
        if event.event_kind == ObservationEvent.KIND_STOP:
            item['stop_count'] += 1
            start_time = open_states.get(event.behavior_id)
            if start_time is not None and event.timestamp_seconds >= start_time:
                item['segment_count'] += 1
                item['total_duration_seconds'] += event.timestamp_seconds - start_time
            open_states[event.behavior_id] = None
            item['is_open'] = False

    for behavior in behaviors:
        start_time = open_states.get(behavior.id)
        if (
            behavior.mode == Behavior.MODE_STATE
            and start_time is not None
            and end_time >= start_time
        ):
            stats[behavior.id]['segment_count'] += 1
            stats[behavior.id]['total_duration_seconds'] += end_time - start_time
            stats[behavior.id]['is_open'] = True

    rows = []
    total_duration = Decimal('0')
    total_points = 0
    open_count = 0
    for behavior in behaviors:
        item = stats[behavior.id]
        total_duration += item['total_duration_seconds']
        total_points += item['point_count']
        if item['is_open']:
            open_count += 1
        if end_time > 0 and behavior.mode == Behavior.MODE_STATE:
            item['occupancy_percent'] = round(
                float((item['total_duration_seconds'] / end_time) * 100), 2
            )
        rows.append({**item, 'total_duration_seconds': float(item['total_duration_seconds'])})

    return {
        'session_event_count': len(events),
        'annotation_count': session.annotations.count(),
        'point_event_count': total_points,
        'open_state_count': open_count,
        'observed_span_seconds': float(end_time),
        'state_duration_seconds': float(total_duration),
        'rows': rows,
    }


def build_timeline_buckets(
    session: ObservationSession,
    duration_hint: str | float | Decimal | None = None,
    bucket_seconds: int = 60,
) -> list[dict]:
    """Summarize events and annotations in consecutive time windows."""
    duration = _session_duration(session, duration_hint)
    if duration <= 0:
        return []

    bucket_map: dict[int, dict] = {}
    ordered_behaviors = list(session.project.behaviors.order_by('sort_order', 'name'))
    behavior_names = {behavior.id: behavior.name for behavior in ordered_behaviors}
    for event in session.events.all():
        bucket_index = int(float(event.timestamp_seconds) // bucket_seconds)
        bucket = bucket_map.setdefault(
            bucket_index,
            {
                'index': bucket_index,
                'start_seconds': bucket_index * bucket_seconds,
                'end_seconds': (bucket_index + 1) * bucket_seconds,
                'event_count': 0,
                'point_count': 0,
                'state_change_count': 0,
                'annotation_count': 0,
                'labels': defaultdict(int),
            },
        )
        bucket['event_count'] += 1
        if event.event_kind == ObservationEvent.KIND_POINT:
            bucket['point_count'] += 1
        else:
            bucket['state_change_count'] += 1
        bucket['labels'][behavior_names[event.behavior_id]] += 1

    for annotation in session.annotations.all():
        bucket_index = int(float(annotation.timestamp_seconds) // bucket_seconds)
        bucket = bucket_map.setdefault(
            bucket_index,
            {
                'index': bucket_index,
                'start_seconds': bucket_index * bucket_seconds,
                'end_seconds': (bucket_index + 1) * bucket_seconds,
                'event_count': 0,
                'point_count': 0,
                'state_change_count': 0,
                'annotation_count': 0,
                'labels': defaultdict(int),
            },
        )
        bucket['annotation_count'] += 1
        bucket['labels'][f'Note: {annotation.title}'] += 1

    results = []
    total_buckets = int((float(duration) // bucket_seconds) + 1)
    for index in range(total_buckets):
        bucket = bucket_map.get(index)
        if bucket is None:
            bucket = {
                'index': index,
                'start_seconds': index * bucket_seconds,
                'end_seconds': (index + 1) * bucket_seconds,
                'event_count': 0,
                'point_count': 0,
                'state_change_count': 0,
                'annotation_count': 0,
                'labels': {},
            }
        else:
            bucket['labels'] = dict(
                sorted(bucket['labels'].items(), key=lambda item: (-item[1], item[0]))[:5]
            )
        results.append(bucket)
    return results


def build_track_rows(
    session: ObservationSession, duration_hint: str | float | Decimal | None = None
) -> list[dict]:
    """Build player timeline tracks for the observation."""
    duration = _session_duration(session, duration_hint)
    behaviors = list(
        session.project.behaviors.select_related('category').order_by('sort_order', 'name')
    )
    tracks: dict[int, dict] = {
        behavior.id: {
            'behavior_id': behavior.id,
            'name': behavior.name,
            'category': behavior.category.name if behavior.category else '',
            'mode': behavior.mode,
            'color': behavior.color,
            'segments': [],
            'points': [],
            'total_duration_seconds': 0.0,
        }
        for behavior in behaviors
    }
    open_states: dict[int, Decimal | None] = {behavior.id: None for behavior in behaviors}
    for event in session.events.all():
        track = tracks[event.behavior_id]
        if event.event_kind == ObservationEvent.KIND_POINT:
            track['points'].append(
                {
                    'event_id': event.id,
                    'seconds': float(event.timestamp_seconds),
                    'label': event.behavior.name,
                }
            )
            continue
        if event.event_kind == ObservationEvent.KIND_START:
            open_states[event.behavior_id] = event.timestamp_seconds
            continue
        start_time = open_states.get(event.behavior_id)
        if start_time is not None and event.timestamp_seconds >= start_time:
            segment = {
                'start_seconds': float(start_time),
                'end_seconds': float(event.timestamp_seconds),
                'start_event_id': next(
                    (
                        item.id
                        for item in session.events.filter(
                            behavior_id=event.behavior_id,
                            event_kind=ObservationEvent.KIND_START,
                            timestamp_seconds=start_time,
                        ).order_by('pk')
                    ),
                    None,
                ),
                'stop_event_id': event.id,
                'open': False,
            }
            track['segments'].append(segment)
            track['total_duration_seconds'] += segment['end_seconds'] - segment['start_seconds']
        open_states[event.behavior_id] = None

    for behavior in behaviors:
        start_time = open_states.get(behavior.id)
        if (
            behavior.mode == Behavior.MODE_STATE
            and start_time is not None
            and duration >= start_time
        ):
            segment = {
                'start_seconds': float(start_time),
                'end_seconds': float(duration),
                'start_event_id': next(
                    (
                        item.id
                        for item in session.events.filter(
                            behavior_id=behavior.id,
                            event_kind=ObservationEvent.KIND_START,
                            timestamp_seconds=start_time,
                        ).order_by('pk')
                    ),
                    None,
                ),
                'stop_event_id': None,
                'open': True,
            }
            tracks[behavior.id]['segments'].append(segment)
            tracks[behavior.id]['total_duration_seconds'] += (
                segment['end_seconds'] - segment['start_seconds']
            )

    return list(tracks.values())


def build_subject_statistics(
    session: ObservationSession, duration_hint: str | float | Decimal | None = None
) -> list[dict]:
    """Group event and duration statistics by subject."""
    duration = _session_duration(session, duration_hint)
    rows: dict[tuple[int, int], dict] = {}
    open_states: dict[tuple[int, int], Decimal | None] = {}
    for event in session.events.all():
        related_subjects = event.all_subjects_ordered or []
        if not related_subjects:
            continue
        for subject in related_subjects:
            key = (subject.id, event.behavior_id)
            item = rows.setdefault(
                key,
                {
                    'subject': subject.name,
                    'behavior': event.behavior.name,
                    'mode': event.behavior.mode,
                    'point_count': 0,
                    'segment_count': 0,
                    'duration_seconds': Decimal('0'),
                },
            )
            open_states.setdefault(key, None)
            if event.event_kind == ObservationEvent.KIND_POINT:
                item['point_count'] += 1
            elif event.event_kind == ObservationEvent.KIND_START:
                open_states[key] = event.timestamp_seconds
            elif event.event_kind == ObservationEvent.KIND_STOP:
                start_time = open_states.get(key)
                if start_time is not None and event.timestamp_seconds >= start_time:
                    item['segment_count'] += 1
                    item['duration_seconds'] += event.timestamp_seconds - start_time
                open_states[key] = None

    for key, start_time in open_states.items():
        if start_time is not None and duration >= start_time:
            item = rows[key]
            item['segment_count'] += 1
            item['duration_seconds'] += duration - start_time

    results = []
    for item in rows.values():
        item['duration_seconds'] = round(float(item['duration_seconds']), 3)
        results.append(item)
    results.sort(key=lambda row: (row['subject'], row['behavior']))
    return results


def build_transition_rows(session: ObservationSession) -> list[dict]:
    """Count successive behavior transitions in the observation."""
    event_rows = list(session.events.all().order_by('timestamp_seconds', 'pk'))
    counters: dict[tuple[str, str], int] = defaultdict(int)
    previous_name = None
    for event in event_rows:
        current_name = event.behavior.name
        if previous_name is not None:
            counters[(previous_name, current_name)] += 1
        previous_name = current_name
    rows = [
        {'from_behavior': source, 'to_behavior': target, 'count': count}
        for (source, target), count in sorted(
            counters.items(), key=lambda item: (-item[1], item[0][0], item[0][1])
        )
    ]
    return rows


def build_audit_rows(session: ObservationSession) -> list[dict]:
    """Serialize attributed changes to an observation in display order."""
    return [
        {
            'action': item.action,
            'action_label': item.get_action_display(),
            'target_type': item.target_type,
            'target_type_label': item.get_target_type_display(),
            'target_id': item.target_id,
            'actor': item.actor.username if item.actor else '',
            'summary': item.summary,
            'payload': item.payload,
            'created_at': item.created_at.isoformat(),
        }
        for item in session.audit_logs.all()
    ]


def build_interval_rows(session: ObservationSession) -> list[dict]:
    """Pair state transitions and report the resulting intervals."""
    rows = []
    for behavior in session.project.behaviors.order_by('sort_order', 'name'):
        timestamps = [
            float(item.timestamp_seconds)
            for item in session.events.filter(behavior=behavior).order_by('timestamp_seconds', 'pk')
        ]
        if len(timestamps) < 2:
            rows.append(
                {
                    'name': behavior.name,
                    'category': behavior.category.name if behavior.category else '',
                    'mode': behavior.mode,
                    'interval_count': 0,
                    'mean_interval_seconds': None,
                    'min_interval_seconds': None,
                    'max_interval_seconds': None,
                }
            )
            continue
        intervals = [
            round(timestamps[i + 1] - timestamps[i], 3) for i in range(len(timestamps) - 1)
        ]
        rows.append(
            {
                'name': behavior.name,
                'category': behavior.category.name if behavior.category else '',
                'mode': behavior.mode,
                'interval_count': len(intervals),
                'mean_interval_seconds': round(sum(intervals) / len(intervals), 3),
                'min_interval_seconds': min(intervals),
                'max_interval_seconds': max(intervals),
            }
        )
    return rows


def build_integrity_report(session: ObservationSession) -> dict:
    """Identify inconsistent event sequences in an observation."""
    issues = []
    open_states: dict[int, Decimal | None] = {}
    for behavior in session.project.behaviors.filter(mode=Behavior.MODE_STATE):
        open_states[behavior.id] = None

    for event in session.events.select_related('behavior').order_by('timestamp_seconds', 'pk'):
        if event.behavior.mode != Behavior.MODE_STATE:
            continue
        start_time = open_states[event.behavior_id]
        if event.event_kind == ObservationEvent.KIND_START:
            if start_time is not None:
                issues.append(
                    {
                        'severity': 'warning',
                        'message': (
                            f'Duplicate START for {event.behavior.name} '
                            f'at {event.timestamp_seconds}s.'
                        ),
                    }
                )
            open_states[event.behavior_id] = event.timestamp_seconds
        elif event.event_kind == ObservationEvent.KIND_STOP:
            if start_time is None:
                issues.append(
                    {
                        'severity': 'warning',
                        'message': (
                            f'STOP without START for {event.behavior.name} '
                            f'at {event.timestamp_seconds}s.'
                        ),
                    }
                )
            else:
                open_states[event.behavior_id] = None

    for behavior in session.project.behaviors.filter(mode=Behavior.MODE_STATE):
        if open_states[behavior.id] is not None:
            issues.append(
                {
                    'severity': 'warning',
                    'message': f'Open state without STOP for {behavior.name}.',
                }
            )

    return {'issue_count': len(issues), 'issues': issues}


def session_analysis_rows(session, duration_hint=None):
    """Return the common time, track, subject, transition and audit tables."""
    return {
        'timeline_buckets': build_timeline_buckets(session, duration_hint=duration_hint),
        'track_rows': build_track_rows(session, duration_hint=duration_hint),
        'subject_rows': build_subject_statistics(session, duration_hint=duration_hint),
        'transition_rows': build_transition_rows(session),
        'audit_rows': build_audit_rows(session),
    }
