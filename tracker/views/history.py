"""Undo and redo recorded changes in the observation player."""

from __future__ import annotations

from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from tracker.models import (
    Behavior,
    Modifier,
    ObservationAuditLog,
    ObservationEvent,
    ObservationSession,
    Subject,
)

from .timecodes import (
    _decimal,
)


def _server_history_key(session_id: int) -> str:
    return f'pybehaviorlog_history_{session_id}'


def _history_event_payload(payload: dict | None) -> dict | None:
    if not isinstance(payload, dict):
        return None
    if isinstance(payload.get('event'), dict):
        return payload['event']
    if 'behavior' in payload and 'timestamp_seconds' in payload:
        return payload
    return None


def _push_server_history(request, session_id: int, entry: dict) -> None:
    key = _server_history_key(session_id)
    stacks = request.session.get(key, {'undo': [], 'redo': []})
    undo_stack = list(stacks.get('undo', []))
    undo_stack.append(entry)
    stacks['undo'] = undo_stack[-50:]
    stacks['redo'] = []
    request.session[key] = stacks
    request.session.modified = True


def _pop_server_history(request, session_id: int, stack_name: str) -> dict | None:
    key = _server_history_key(session_id)
    stacks = request.session.get(key, {'undo': [], 'redo': []})
    stack = list(stacks.get(stack_name, []))
    if not stack:
        return None
    entry = stack.pop()
    stacks[stack_name] = stack
    request.session[key] = stacks
    request.session.modified = True
    return entry


def _push_redo_history(request, session_id: int, entry: dict) -> None:
    key = _server_history_key(session_id)
    stacks = request.session.get(key, {'undo': [], 'redo': []})
    redo_stack = list(stacks.get('redo', []))
    redo_stack.append(entry)
    stacks['redo'] = redo_stack[-50:]
    request.session[key] = stacks
    request.session.modified = True


def _restore_history_entry(request, session_id: int, entry: dict, *, to_stack: str) -> None:
    key = _server_history_key(session_id)
    stacks = request.session.get(key, {'undo': [], 'redo': []})
    target_stack = list(stacks.get(to_stack, []))
    target_stack.append(entry)
    stacks[to_stack] = target_stack[-50:]
    request.session[key] = stacks
    request.session.modified = True


def _create_event_from_snapshot(session: ObservationSession, snapshot: dict) -> ObservationEvent:
    behavior = get_object_or_404(Behavior, project=session.project, pk=snapshot.get('behavior_id'))
    event = ObservationEvent.objects.create(
        session=session,
        behavior=behavior,
        event_kind=snapshot.get('event_kind') or ObservationEvent.KIND_POINT,
        timestamp_seconds=_decimal(snapshot.get('timestamp_seconds'), default='0'),
        frame_index=snapshot.get('frame_index') or None,
        comment=(snapshot.get('comment') or '').strip(),
        subject_id=snapshot.get('subject_id') or None,
    )
    modifier_ids = [
        int(item['id'])
        for item in snapshot.get('modifiers', [])
        if isinstance(item, dict) and item.get('id')
    ]
    subject_ids = [
        int(item['id'])
        for item in snapshot.get('subjects', [])
        if isinstance(item, dict) and item.get('id')
    ]
    if modifier_ids:
        event.modifiers.set(Modifier.objects.filter(project=session.project, pk__in=modifier_ids))
    if subject_ids:
        subjects = list(Subject.objects.filter(project=session.project, pk__in=subject_ids))
        event.subjects.set(subjects)
        if not event.subject_id and subjects:
            event.subject = subjects[0]
            event.save(update_fields=['subject'])
    return event


def _apply_history_entry(session: ObservationSession, entry: dict, *, direction: str) -> str:
    action = entry.get('action')
    before = _history_event_payload(entry.get('before'))
    after = _history_event_payload(entry.get('after'))
    if action == ObservationAuditLog.ACTION_CREATE:
        if direction == 'undo' and after:
            ObservationEvent.objects.filter(session=session, pk=after.get('id')).delete()
            return 'create'
        if direction == 'redo' and after:
            recreated = _create_event_from_snapshot(session, after)
            after['id'] = recreated.id
            return 'create'
    if action == ObservationAuditLog.ACTION_DELETE:
        if direction == 'undo' and before:
            recreated = _create_event_from_snapshot(session, before)
            before['id'] = recreated.id
            return 'delete'
        if direction == 'redo' and before:
            ObservationEvent.objects.filter(session=session, pk=before.get('id')).delete()
            return 'delete'
    if action == ObservationAuditLog.ACTION_UPDATE and before and after:
        snapshot = before if direction == 'undo' else after
        event = get_object_or_404(
            ObservationEvent, session=session, pk=(after.get('id') or before.get('id'))
        )
        behavior = get_object_or_404(
            Behavior, project=session.project, pk=snapshot.get('behavior_id')
        )
        event.behavior = behavior
        event.event_kind = snapshot.get('event_kind') or event.event_kind
        event.timestamp_seconds = _decimal(snapshot.get('timestamp_seconds'), default='0')
        event.frame_index = snapshot.get('frame_index') or None
        event.comment = (snapshot.get('comment') or '').strip()
        event.subject_id = snapshot.get('subject_id') or None
        event.save(
            update_fields=[
                'behavior',
                'event_kind',
                'timestamp_seconds',
                'frame_index',
                'comment',
                'subject',
            ]
        )
        modifier_ids = [
            int(item['id'])
            for item in snapshot.get('modifiers', [])
            if isinstance(item, dict) and item.get('id')
        ]
        subject_ids = [
            int(item['id'])
            for item in snapshot.get('subjects', [])
            if isinstance(item, dict) and item.get('id')
        ]
        event.modifiers.set(Modifier.objects.filter(project=session.project, pk__in=modifier_ids))
        subjects = list(Subject.objects.filter(project=session.project, pk__in=subject_ids))
        event.subjects.set(subjects)
        if not event.subject_id and subjects:
            event.subject = subjects[0]
            event.save(update_fields=['subject'])
        return 'update'
    raise ValueError(_('No undo or redo information is available for this operation.'))
