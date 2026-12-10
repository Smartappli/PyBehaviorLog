"""Handle event and annotation changes from the observation player."""

from __future__ import annotations

import json

from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from tracker.models import (
    Behavior,
    Modifier,
    ObservationAuditLog,
    ObservationEvent,
    SessionAnnotation,
    Subject,
)

from .access import (
    _require_editable_session,
    _require_project_reviewer,
    accessible_projects_qs,
    get_accessible_session,
)
from .constants import (
    INVALID_JSON_PAYLOAD,
)
from .events import (
    resolve_event_kind,
    serialize_annotation,
    serialize_event,
    serialize_segment,
)
from .history import (
    _apply_history_entry,
    _pop_server_history,
    _push_redo_history,
    _push_server_history,
    _restore_history_entry,
)
from .media import (
    _relative_media_path,
    build_media_analysis,
)
from .statistics import (
    build_audit_rows,
    build_integrity_report,
    build_interval_rows,
    build_statistics,
    build_subject_statistics,
    build_timeline_buckets,
    build_track_rows,
    build_transition_rows,
    compute_state_status,
)
from .timecodes import (
    _decimal,
)


@login_required
@require_GET
def session_events_json(request, pk: int):
    """Return the current player events, annotations and session statistics."""
    session = get_accessible_session(request.user, pk)
    duration_hint = request.GET.get('duration')
    events = [serialize_event(event) for event in session.events.all()]
    return JsonResponse(
        {
            'events': events,
            'annotations': [serialize_annotation(item) for item in session.annotations.all()],
            'segments': [
                serialize_segment(item)
                for item in session.segments.select_related('assignee', 'reviewer').all()
            ],
            'state_status': compute_state_status(session),
            'stats': build_statistics(session, duration_hint=duration_hint),
            'timeline_buckets': build_timeline_buckets(session, duration_hint=duration_hint),
            'track_rows': build_track_rows(session, duration_hint=duration_hint),
            'subject_rows': build_subject_statistics(session, duration_hint=duration_hint),
            'transition_rows': build_transition_rows(session),
            'audit_rows': build_audit_rows(session),
            'interval_rows': build_interval_rows(session),
            'integrity_report': build_integrity_report(session),
            'workflow_status': session.workflow_status,
            'review_notes': session.review_notes,
            'synced_videos': [
                {
                    'id': link.video_id,
                    'title': link.video.title,
                    'url': link.video.file.url,
                    'sort_order': link.sort_order,
                    'relative_path': _relative_media_path(link.video),
                }
                for link in session.video_links.select_related('video').order_by('sort_order', 'pk')
            ],
            'media_analysis': build_media_analysis(session),
        }
    )


@login_required
@require_POST
def event_create_api(request, pk: int):
    """Record a coded event and add it to the session history."""
    session = get_accessible_session(request.user, pk)
    _require_editable_session(session, request.user)
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': _(INVALID_JSON_PAYLOAD)}, status=400)

    behavior = get_object_or_404(Behavior, pk=payload.get('behavior_id'), project=session.project)
    timestamp_seconds = _decimal(payload.get('timestamp_seconds'), default='0')
    modifier_ids = payload.get('modifier_ids') or []
    subject_ids = payload.get('subject_ids') or []
    try:
        modifiers, subjects = _event_participants(session.project, modifier_ids, subject_ids)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    event = ObservationEvent.objects.create(
        session=session,
        behavior=behavior,
        subject=subjects[0] if subjects else None,
        event_kind=resolve_event_kind(session, behavior, payload.get('event_kind')),
        timestamp_seconds=timestamp_seconds,
        comment=(payload.get('comment') or '').strip(),
        frame_index=payload.get('frame_index') or None,
    )
    if modifiers:
        event.modifiers.set(modifiers)
    if subjects:
        event.subjects.set(subjects)
    event_snapshot = serialize_event(event)
    _push_server_history(
        request,
        session.id,
        {'target': 'event', 'action': ObservationAuditLog.ACTION_CREATE, 'after': event_snapshot},
    )
    ObservationAuditLog.objects.create(
        session=session,
        actor=request.user,
        action=ObservationAuditLog.ACTION_CREATE,
        target_type=ObservationAuditLog.TARGET_EVENT,
        target_id=event.id,
        summary=f'Created event {event.behavior.name} at {event.timestamp_seconds}s.',
        payload={'event': event_snapshot},
    )
    return JsonResponse(
        {'event': serialize_event(event), 'state_status': compute_state_status(session)}, status=201
    )


@login_required
@require_POST
def event_update_api(request, pk: int):
    """Validate changes to a recorded event and retain its previous state for undo."""
    event = get_object_or_404(
        ObservationEvent.objects.select_related('session__project', 'behavior'), pk=pk
    )
    session = get_accessible_session(request.user, event.session_id)
    _require_editable_session(session, request.user)
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': _(INVALID_JSON_PAYLOAD)}, status=400)

    behavior = get_object_or_404(
        Behavior, pk=payload.get('behavior_id', event.behavior_id), project=session.project
    )
    timestamp_seconds = _decimal(
        payload.get('timestamp_seconds', event.timestamp_seconds), default='0'
    )
    modifier_ids = payload.get('modifier_ids', list(event.modifiers.values_list('id', flat=True)))
    subject_ids = payload.get(
        'subject_ids',
        list(event.subjects.values_list('id', flat=True))
        or ([event.subject_id] if event.subject_id else []),
    )
    try:
        modifiers, subjects = _event_participants(session.project, modifier_ids, subject_ids)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    explicit_kind = payload.get('event_kind', event.event_kind)
    if behavior.mode == Behavior.MODE_POINT:
        explicit_kind = ObservationEvent.KIND_POINT
    elif explicit_kind not in {ObservationEvent.KIND_START, ObservationEvent.KIND_STOP}:
        return JsonResponse({'error': _('Invalid event_kind for a state behavior.')}, status=400)

    before_snapshot = serialize_event(event)
    event.behavior = behavior
    event.event_kind = explicit_kind
    event.timestamp_seconds = timestamp_seconds
    event.comment = (payload.get('comment') or '').strip()
    event.frame_index = payload.get('frame_index', event.frame_index)
    event.subject = subjects[0] if subjects else None
    event.save(
        update_fields=[
            'behavior',
            'event_kind',
            'timestamp_seconds',
            'comment',
            'frame_index',
            'subject',
        ]
    )
    event.modifiers.set(modifiers)
    event.subjects.set(subjects)
    after_snapshot = serialize_event(event)
    _push_server_history(
        request,
        session.id,
        {
            'target': 'event',
            'action': ObservationAuditLog.ACTION_UPDATE,
            'before': before_snapshot,
            'after': after_snapshot,
        },
    )
    ObservationAuditLog.objects.create(
        session=session,
        actor=request.user,
        action=ObservationAuditLog.ACTION_UPDATE,
        target_type=ObservationAuditLog.TARGET_EVENT,
        target_id=event.id,
        summary=f'Updated event {event.behavior.name} at {event.timestamp_seconds}s.',
        payload={'before': before_snapshot, 'after': after_snapshot},
    )
    return JsonResponse(
        {'event': serialize_event(event), 'state_status': compute_state_status(session)}
    )


@login_required
@require_POST
def event_delete_api(request, pk: int):
    """Remove an event and retain its snapshot for undo."""
    event = get_object_or_404(ObservationEvent.objects.select_related('session__project'), pk=pk)
    if event.session.project_id not in set(
        accessible_projects_qs(request.user).values_list('id', flat=True)
    ):
        raise Http404(_('Event not found.'))
    session = get_accessible_session(request.user, event.session_id)
    _require_editable_session(session, request.user)
    payload = serialize_event(event)
    event.delete()
    _push_server_history(
        request,
        session.id,
        {'target': 'event', 'action': ObservationAuditLog.ACTION_DELETE, 'before': payload},
    )
    ObservationAuditLog.objects.create(
        session=session,
        actor=request.user,
        action=ObservationAuditLog.ACTION_DELETE,
        target_type=ObservationAuditLog.TARGET_EVENT,
        target_id=payload['id'],
        summary=f'Deleted event {payload["behavior"]} at {payload["timestamp_seconds"]}s.',
        payload={'event': payload},
    )
    return JsonResponse({'ok': True, 'state_status': compute_state_status(session)})


@login_required
@require_POST
def session_undo_api(request, pk: int):
    """Undo the latest reversible player change for this session."""
    session = get_accessible_session(request.user, pk)
    _require_editable_session(session, request.user)
    entry = _pop_server_history(request, session.id, 'undo')
    if entry is None:
        return JsonResponse({'error': _('Nothing to undo.')}, status=400)
    try:
        applied_action = _apply_history_entry(session, entry, direction='undo')
    except ValueError:
        return JsonResponse({'error': _('Unable to apply undo operation.')}, status=400)
    _push_redo_history(request, session.id, entry)
    ObservationAuditLog.objects.create(
        session=session,
        actor=request.user,
        action=ObservationAuditLog.ACTION_UPDATE,
        target_type=ObservationAuditLog.TARGET_SESSION,
        target_id=session.id,
        summary=f'Undo {applied_action} operation.',
        payload={'history_action': applied_action, 'direction': 'undo'},
    )
    return JsonResponse(
        {
            'ok': True,
            'history_action': applied_action,
            'state_status': compute_state_status(session),
        }
    )


@login_required
@require_POST
def session_redo_api(request, pk: int):
    """Reapply the most recently undone player change."""
    session = get_accessible_session(request.user, pk)
    _require_editable_session(session, request.user)
    entry = _pop_server_history(request, session.id, 'redo')
    if entry is None:
        return JsonResponse({'error': _('Nothing to redo.')}, status=400)
    try:
        applied_action = _apply_history_entry(session, entry, direction='redo')
    except ValueError:
        return JsonResponse({'error': _('Unable to apply redo operation.')}, status=400)
    _restore_history_entry(request, session.id, entry, to_stack='undo')
    ObservationAuditLog.objects.create(
        session=session,
        actor=request.user,
        action=ObservationAuditLog.ACTION_UPDATE,
        target_type=ObservationAuditLog.TARGET_SESSION,
        target_id=session.id,
        summary=f'Redo {applied_action} operation.',
        payload={'history_action': applied_action, 'direction': 'redo'},
    )
    return JsonResponse(
        {
            'ok': True,
            'history_action': applied_action,
            'state_status': compute_state_status(session),
        }
    )


@login_required
@require_POST
def annotation_create_api(request, pk: int):
    """Add a timestamped note to a reviewable observation."""
    session = get_accessible_session(request.user, pk)
    _require_project_reviewer(
        request.user, session.project, _('You need reviewer permissions to create annotations.')
    )
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': _(INVALID_JSON_PAYLOAD)}, status=400)
    annotation = SessionAnnotation.objects.create(
        session=session,
        timestamp_seconds=_decimal(payload.get('timestamp_seconds'), default='0'),
        title=(payload.get('title') or 'Note').strip()[:120] or 'Note',
        note=(payload.get('note') or '').strip(),
        color=(payload.get('color') or '#f59e0b')[:7],
        created_by=request.user,
    )
    ObservationAuditLog.objects.create(
        session=session,
        actor=request.user,
        action=ObservationAuditLog.ACTION_CREATE,
        target_type=ObservationAuditLog.TARGET_ANNOTATION,
        target_id=annotation.id,
        summary=f'Created annotation {annotation.title} at {annotation.timestamp_seconds}s.',
        payload=serialize_annotation(annotation),
    )
    return JsonResponse({'annotation': serialize_annotation(annotation)}, status=201)


@login_required
@require_POST
def annotation_update_api(request, pk: int):
    """Update a review note and record the change in the audit log."""
    annotation = get_object_or_404(
        SessionAnnotation.objects.select_related('session__project'), pk=pk
    )
    session = get_accessible_session(request.user, annotation.session_id)
    _require_project_reviewer(
        request.user, session.project, _('You need reviewer permissions to update annotations.')
    )
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except json.JSONDecodeError:
        return JsonResponse({'error': _(INVALID_JSON_PAYLOAD)}, status=400)
    annotation.timestamp_seconds = _decimal(
        payload.get('timestamp_seconds', annotation.timestamp_seconds), default='0'
    )
    annotation.title = (payload.get('title') or annotation.title).strip()[:120] or 'Note'
    annotation.note = (payload.get('note') or '').strip()
    annotation.color = (payload.get('color') or annotation.color)[:7]
    annotation.save(update_fields=['timestamp_seconds', 'title', 'note', 'color'])
    ObservationAuditLog.objects.create(
        session=session,
        actor=request.user,
        action=ObservationAuditLog.ACTION_UPDATE,
        target_type=ObservationAuditLog.TARGET_ANNOTATION,
        target_id=annotation.id,
        summary=f'Updated annotation {annotation.title} at {annotation.timestamp_seconds}s.',
        payload=serialize_annotation(annotation),
    )
    return JsonResponse({'annotation': serialize_annotation(annotation), 'session_id': session.id})


@login_required
@require_POST
def annotation_delete_api(request, pk: int):
    """Remove a session note and retain its details in the audit trail."""
    annotation = get_object_or_404(
        SessionAnnotation.objects.select_related('session__project'), pk=pk
    )
    if annotation.session.project_id not in set(
        accessible_projects_qs(request.user).values_list('id', flat=True)
    ):
        raise Http404(_('Annotation not found.'))
    _require_editable_session(annotation.session)
    payload = serialize_annotation(annotation)
    session = annotation.session
    annotation.delete()
    ObservationAuditLog.objects.create(
        session=session,
        actor=request.user,
        action=ObservationAuditLog.ACTION_DELETE,
        target_type=ObservationAuditLog.TARGET_ANNOTATION,
        target_id=payload['id'],
        summary=f'Deleted annotation {payload["title"]} at {payload["timestamp_seconds"]}s.',
        payload=payload,
    )
    return JsonResponse({'ok': True})


def _event_participants(project, modifier_ids, subject_ids):
    if not isinstance(modifier_ids, list):
        raise ValueError(_('modifier_ids must be a list.'))
    if not isinstance(subject_ids, list):
        raise ValueError(_('subject_ids must be a list.'))
    try:
        normalized_modifier_ids = [int(value) for value in modifier_ids]
        normalized_subject_ids = [int(value) for value in subject_ids]
    except (TypeError, ValueError) as exc:
        raise ValueError(_('Invalid modifier_ids or subject_ids.')) from exc
    modifiers = list(Modifier.objects.filter(project=project, pk__in=normalized_modifier_ids))
    subjects = list(
        Subject.objects.filter(project=project, pk__in=normalized_subject_ids).prefetch_related(
            'groups'
        )
    )
    if {modifier.pk for modifier in modifiers} != set(normalized_modifier_ids):
        raise ValueError(_('One or more modifiers are invalid.'))
    if {subject.pk for subject in subjects} != set(normalized_subject_ids):
        raise ValueError(_('One or more subjects are invalid.'))
    return modifiers, subjects
