"""Project-level statistics, shortcuts and inter-observer agreement."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from django.db.models import Prefetch

from tracker.models import Behavior, ObservationEvent, ObservationSession, Project

from .access import get_accessible_session
from .statistics import build_statistics, build_subject_statistics, build_transition_rows
from .timecodes import _session_duration


def build_project_statistics(project: Project) -> dict:
    """Aggregate observation counts and behavior statistics across a project."""
    sessions = list(
        project.sessions.select_related('observer', 'video').prefetch_related(
            Prefetch(
                'events',
                queryset=ObservationEvent.objects.select_related('behavior', 'behavior__category')
                .prefetch_related('modifiers')
                .order_by('timestamp_seconds', 'pk'),
            ),
            'annotations',
        )
    )
    aggregate: dict[int, dict] = {}
    session_rows = []
    total_events = 0
    total_annotations = 0
    total_span = 0.0

    for behavior in project.behaviors.select_related('category').order_by('sort_order', 'name'):
        aggregate[behavior.id] = {
            'name': behavior.name,
            'category': behavior.category.name if behavior.category else '',
            'mode': behavior.mode,
            'color': behavior.color,
            'session_count': 0,
            'point_count': 0,
            'start_count': 0,
            'stop_count': 0,
            'segment_count': 0,
            'duration_seconds': 0.0,
        }

    for session in sessions:
        stats = build_statistics(session)
        total_events += stats['session_event_count']
        total_annotations += stats['annotation_count']
        total_span += stats['observed_span_seconds']
        session_rows.append(
            {
                'session_id': session.id,
                'title': session.title,
                'observer': session.observer.username if session.observer else '',
                'video': session.primary_label,
                'synced_video_count': session.video_links.count(),
                'event_count': stats['session_event_count'],
                'annotation_count': stats['annotation_count'],
                'point_event_count': stats['point_event_count'],
                'open_state_count': stats['open_state_count'],
                'observed_span_seconds': stats['observed_span_seconds'],
                'state_duration_seconds': stats['state_duration_seconds'],
            }
        )
        for row in stats['rows']:
            item = aggregate[row['behavior_id']]
            if (
                row['point_count']
                or row['segment_count']
                or row['start_count']
                or row['stop_count']
            ):
                item['session_count'] += 1
            item['point_count'] += row['point_count']
            item['start_count'] += row['start_count']
            item['stop_count'] += row['stop_count']
            item['segment_count'] += row['segment_count']
            item['duration_seconds'] += row['total_duration_seconds']

    behavior_rows = []
    for item in aggregate.values():
        item['duration_seconds'] = round(item['duration_seconds'], 3)
        behavior_rows.append(item)

    behavior_rows.sort(key=lambda row: (row['category'], row['name']))
    session_rows.sort(key=lambda row: row['title'])
    subject_rows = []
    transition_rows = []
    for session in sessions:
        subject_rows.extend(build_subject_statistics(session))
        transition_rows.extend(build_transition_rows(session))

    return {
        'project_name': project.name,
        'session_count': len(sessions),
        'video_count': project.videos.count(),
        'behavior_count': project.behaviors.count(),
        'annotation_count': total_annotations,
        'event_count': total_events,
        'observed_span_seconds': round(total_span, 3),
        'session_rows': session_rows,
        'behavior_rows': behavior_rows,
        'subject_rows': subject_rows,
        'transition_rows': transition_rows,
    }


def build_keyboard_profile_payload(project: Project) -> dict[str, dict[str, str]]:
    """Snapshot the current project shortcut assignments into serializable mappings."""
    return {
        'behavior_bindings': {
            str(item.pk): item.key_binding.upper()
            for item in project.behaviors.order_by('sort_order', 'name')
            if item.key_binding
        },
        'modifier_bindings': {
            str(item.pk): item.key_binding.upper()
            for item in project.modifiers.order_by('sort_order', 'name')
            if item.key_binding
        },
        'subject_bindings': {
            str(item.pk): item.key_binding.upper()
            for item in project.subjects.order_by('sort_order', 'name')
            if item.key_binding
        },
    }


def _bucket_signature(session: ObservationSession, bucket_seconds: int = 1) -> list[str]:
    """Create a canonical state/point signature timeline for agreement analysis."""
    duration = int(max(1, float(_session_duration(session))))
    signatures: list[str] = []
    active_states: set[str] = set()
    events = list(session.events.select_related('behavior').order_by('timestamp_seconds', 'pk'))
    index = 0
    for bucket in range(duration + 1):
        bucket_start = Decimal(str(bucket * bucket_seconds))
        bucket_end = Decimal(str((bucket + 1) * bucket_seconds))
        point_labels: list[str] = []
        while index < len(events) and events[index].timestamp_seconds < bucket_end:
            event = events[index]
            _record_bucket_event(event, bucket_start, active_states, point_labels)
            index += 1
        signature_parts = sorted(active_states) + [
            f'POINT:{label}' for label in sorted(point_labels)
        ]
        signatures.append(' | '.join(signature_parts) if signature_parts else '∅')
    return signatures


def _record_bucket_event(event, bucket_start, active_states, point_labels):
    label = event.behavior.name
    if event.behavior.mode != Behavior.MODE_STATE:
        if event.timestamp_seconds >= bucket_start:
            point_labels.append(label)
    elif event.event_kind == ObservationEvent.KIND_START:
        active_states.add(label)
    elif event.event_kind == ObservationEvent.KIND_STOP:
        active_states.discard(label)


def build_agreement_analysis(
    reference_session: ObservationSession,
    comparison_session: ObservationSession,
    bucket_seconds: int = 1,
) -> dict:
    """Compute a simple pairwise agreement summary and confusion counts."""
    reference = _bucket_signature(reference_session, bucket_seconds=bucket_seconds)
    comparison = _bucket_signature(comparison_session, bucket_seconds=bucket_seconds)
    bucket_count = min(len(reference), len(comparison))
    if bucket_count == 0:
        return {
            'bucket_seconds': bucket_seconds,
            'bucket_count': 0,
            'percent_agreement': 0.0,
            'cohen_kappa': None,
            'confusion_rows': [],
        }
    reference = reference[:bucket_count]
    comparison = comparison[:bucket_count]
    labels = sorted(set(reference) | set(comparison))
    matches = sum(1 for left, right in zip(reference, comparison, strict=False) if left == right)
    p0 = matches / bucket_count
    kappa = _agreement_kappa(reference, labels, comparison, bucket_count, p0)
    confusion: dict[tuple[str, str], int] = defaultdict(int)
    for left, right in zip(reference, comparison, strict=False):
        confusion[(left, right)] += 1
    confusion_rows = [
        {'reference_label': left, 'comparison_label': right, 'count': count}
        for (left, right), count in sorted(
            confusion.items(), key=lambda item: (-item[1], item[0][0], item[0][1])
        )
    ]
    return {
        'bucket_seconds': bucket_seconds,
        'bucket_count': bucket_count,
        'percent_agreement': round(p0 * 100, 2),
        'cohen_kappa': kappa,
        'confusion_rows': confusion_rows,
    }


def _agreement_kappa(reference, labels, comparison, bucket_count, p0):
    ref_counts = {label: reference.count(label) for label in labels}
    cmp_counts = {label: comparison.count(label) for label in labels}
    pe = sum(
        (ref_counts[label] / bucket_count) * (cmp_counts[label] / bucket_count) for label in labels
    )
    kappa = None
    if pe < 1:
        kappa = round((p0 - pe) / (1 - pe), 4)
    return kappa


def agreement_sessions(user, project, reference_id, comparison_id):
    """Resolve both sessions within the project before computing observer agreement."""
    if reference_id and comparison_id:
        reference = get_accessible_session(user, int(reference_id))
        comparison = get_accessible_session(user, int(comparison_id))
        if reference.project_id == project.pk and comparison.project_id == project.pk:
            return reference, comparison
    return None
