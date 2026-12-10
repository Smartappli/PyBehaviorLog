"""Serialize events, segments and annotations and resolve event kinds."""

from __future__ import annotations

from tracker.models import (
    Behavior,
    ObservationEvent,
    ObservationSegment,
    ObservationSession,
    SessionAnnotation,
)


def serialize_event(event: ObservationEvent) -> dict:
    """Return the event fields used by the session API and exchange formats."""
    modifiers = list(
        event.modifiers.order_by('sort_order', 'name').values('id', 'name', 'key_binding')
    )
    subjects = [
        {
            'id': subject.id,
            'name': subject.name,
            'key_binding': subject.key_binding,
            'color': subject.color,
            'groups': [group.name for group in subject.groups.order_by('sort_order', 'name')],
        }
        for subject in event.all_subjects_ordered
    ]
    return {
        'id': event.pk,
        'behavior': event.behavior.name,
        'behavior_id': event.behavior_id,
        'behavior_mode': event.behavior.mode,
        'category': event.behavior.category.name if event.behavior.category else '',
        'color': event.behavior.color,
        'event_kind': event.event_kind,
        'timestamp_seconds': float(event.timestamp_seconds),
        'frame_index': event.frame_index,
        'comment': event.comment,
        'subject': event.subject.name if event.subject_id else '',
        'subject_id': event.subject_id,
        'subjects': subjects,
        'subjects_display': ', '.join(item['name'] for item in subjects),
        'modifiers': modifiers,
        'created_at': event.created_at.isoformat(),
    }


def serialize_annotation(annotation: SessionAnnotation) -> dict:
    """Return the annotation fields used by the session API and exchange formats."""
    return {
        'id': annotation.pk,
        'timestamp_seconds': float(annotation.timestamp_seconds),
        'title': annotation.title,
        'note': annotation.note,
        'color': annotation.color,
        'created_by': annotation.created_by.username if annotation.created_by else '',
        'created_at': annotation.created_at.isoformat(),
    }


def serialize_segment(segment: ObservationSegment) -> dict:
    """Return the segment fields used by the session API and exchange formats."""
    return {
        'id': segment.pk,
        'title': segment.title,
        'start_seconds': float(segment.start_seconds),
        'end_seconds': float(segment.end_seconds),
        'duration_seconds': segment.duration_seconds,
        'status': segment.status,
        'assignee': segment.assignee.username if segment.assignee else '',
        'reviewer': segment.reviewer.username if segment.reviewer else '',
        'notes': segment.notes,
    }


def resolve_event_kind(
    session: ObservationSession, behavior: Behavior, explicit_kind: str | None
) -> str:
    """Choose the next point or state transition for a coded behavior."""
    if behavior.mode == Behavior.MODE_POINT:
        return ObservationEvent.KIND_POINT
    if explicit_kind in {ObservationEvent.KIND_START, ObservationEvent.KIND_STOP}:
        return explicit_kind
    is_open = False
    for event in session.events.filter(behavior=behavior).order_by('timestamp_seconds', 'pk'):
        if event.event_kind == ObservationEvent.KIND_START:
            is_open = True
        elif event.event_kind == ObservationEvent.KIND_STOP:
            is_open = False
    return ObservationEvent.KIND_STOP if is_open else ObservationEvent.KIND_START
