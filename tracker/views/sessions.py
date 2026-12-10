"""Manage observation sessions, workflow transitions and the player."""

from __future__ import annotations

import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from tracker.forms import (
    DeleteConfirmForm,
    ObservationSegmentForm,
    ObservationSessionForm,
    SessionImportForm,
)
from tracker.models import Behavior, ObservationAuditLog, ObservationEvent, ObservationSession

from .access import (
    _require_editable_session,
    _require_project_editor,
    accessible_projects_qs,
    get_accessible_session,
    require_form_methods,
)
from .constants import (
    DELETE_CONFIRM_TEMPLATE,
    INVALID_JSON_PAYLOAD,
)
from .events import (
    serialize_event,
)
from .import_files import (
    load_session_import_payload,
)
from .media import (
    build_media_analysis,
)
from .session_data import (
    _sync_session_videos,
)
from .session_import import (
    import_session_payload,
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
    _session_duration,
)


@login_required
@require_form_methods
def session_create(request, pk: int):  # pragma: no cover
    """Create an observation with project-scoped resources and variables."""
    project = get_object_or_404(
        accessible_projects_qs(request.user).prefetch_related('videos', 'keyboard_profiles'), pk=pk
    )
    _require_project_editor(
        request.user, project, _('You need editor permissions to create sessions.')
    )
    form = ObservationSessionForm(request.POST or None, project=project)
    if request.method == 'POST' and form.is_valid():
        session = form.save(commit=False)
        session.project = project
        session.observer = request.user
        session.save()
        if session.template_id and not session.title:
            session.title = session.template.name
            session.save(update_fields=['title'])
        form.save_variable_values(session)
        _sync_session_videos(session, form.cleaned_data['additional_videos'])
        messages.success(request, _('Session created.'))
        return redirect(session)
    return render(
        request, 'tracker/session_form.html', {'form': form, 'project': project, 'mode': 'create'}
    )


@login_required
@require_form_methods
def session_update(request, pk: int):  # pragma: no cover
    """Edit the observation settings, media and independent variables."""
    session = get_accessible_session(request.user, pk)
    _require_project_editor(
        request.user, session.project, _('You need editor permissions to update sessions.')
    )
    form = ObservationSessionForm(request.POST or None, instance=session, project=session.project)
    if request.method == 'POST' and form.is_valid():
        session = form.save()
        form.save_variable_values(session)
        _sync_session_videos(session, form.cleaned_data['additional_videos'])
        messages.success(request, _('Session updated.'))
        return redirect(session)
    return render(
        request,
        'tracker/session_form.html',
        {'form': form, 'project': session.project, 'session': session, 'mode': 'update'},
    )


@login_required
@require_form_methods
def session_delete(request, pk: int):  # pragma: no cover
    """Confirm and delete an editable observation."""
    session = get_accessible_session(request.user, pk)
    if not session.project.can_edit(request.user) and session.observer_id != request.user.id:
        raise PermissionDenied(_('Only editors or the assigned observer can delete the session.'))
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        project = session.project
        session.delete()
        messages.success(request, _('Session deleted.'))
        return redirect(project)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {
            'form': form,
            'object_label': f'the session “{session.title}”',
            'project': session.project,
        },
    )


@login_required
@require_form_methods
def session_import_json(request, pk: int):  # pragma: no cover
    """Import an observation file and report the resulting events and annotations."""
    session = get_accessible_session(request.user, pk)
    _require_editable_session(session, request.user)
    form = SessionImportForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        try:
            payload, import_report = load_session_import_payload(form.cleaned_data['file'], session)
            event_count, annotation_count = import_session_payload(
                session, payload, clear_existing=form.cleaned_data['clear_existing']
            )
        except json.JSONDecodeError:
            messages.error(request, _('The uploaded JSON file is invalid.'))
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            ObservationAuditLog.objects.create(
                session=session,
                actor=request.user,
                action=ObservationAuditLog.ACTION_IMPORT,
                target_type=ObservationAuditLog.TARGET_IMPORT,
                target_id=session.id,
                summary=f'Imported {event_count} events and {annotation_count} annotations from {import_report.get("detected_format", "unknown")}.',
                payload={
                    'event_count': event_count,
                    'annotation_count': annotation_count,
                    'import_report': import_report,
                },
            )
            for warning in import_report.get('warnings', []):
                messages.warning(request, warning)
            messages.success(
                request,
                _(
                    'Import complete from %(format)s. Imported events: %(events)s. Imported annotations: %(annotations)s.'
                )
                % {
                    'format': import_report.get('detected_format', _('unknown format')),
                    'events': event_count,
                    'annotations': annotation_count,
                },
            )
            return redirect(session)
    return render(
        request,
        'tracker/session_import.html',
        {'form': form, 'session': session, 'project': session.project},
    )


def close_open_state_events(session: ObservationSession, actor, timestamp_seconds=None) -> int:
    """Insert STOP events at the end of the session for still-open state events."""
    if timestamp_seconds is None:
        timestamp_seconds = _session_duration(session)
    stop_at = _decimal(timestamp_seconds, default='0')
    open_states: dict[int, bool] = {
        behavior.id: False
        for behavior in session.project.behaviors.filter(mode=Behavior.MODE_STATE)
    }
    for event in session.events.select_related('behavior').order_by('timestamp_seconds', 'pk'):
        if event.behavior.mode != Behavior.MODE_STATE:
            continue
        if event.event_kind == ObservationEvent.KIND_START:
            open_states[event.behavior_id] = True
        elif event.event_kind == ObservationEvent.KIND_STOP:
            open_states[event.behavior_id] = False

    created = 0
    for behavior in session.project.behaviors.filter(mode=Behavior.MODE_STATE).order_by(
        'sort_order', 'name'
    ):
        if not open_states.get(behavior.id):
            continue
        event = ObservationEvent.objects.create(
            session=session,
            behavior=behavior,
            event_kind=ObservationEvent.KIND_STOP,
            timestamp_seconds=stop_at,
            comment=_('Automatically inserted STOP for an open state.'),
        )
        ObservationAuditLog.objects.create(
            session=session,
            actor=actor,
            action=ObservationAuditLog.ACTION_UPDATE,
            target_type=ObservationAuditLog.TARGET_EVENT,
            target_id=event.id,
            summary=f'Inserted STOP for open state {behavior.name}.',
            payload=serialize_event(event),
        )
        created += 1
    return created


@login_required
@require_POST
def session_workflow_action(request, pk: int):
    """Apply a review or coding action to an observation."""
    session = get_accessible_session(request.user, pk)
    try:
        payload = json.loads(request.body.decode('utf-8')) if request.body else request.POST.dict()
    except json.JSONDecodeError:
        return JsonResponse({'error': _(INVALID_JSON_PAYLOAD)}, status=400)
    action = payload.get('action')
    review_notes = (payload.get('review_notes') or session.review_notes or '').strip()
    status_map = {
        'submit': ObservationSession.STATUS_IN_REVIEW,
        'validate': ObservationSession.STATUS_VALIDATED,
        'lock': ObservationSession.STATUS_LOCKED,
        'unlock': ObservationSession.STATUS_DRAFT,
        'reopen': ObservationSession.STATUS_DRAFT,
        'save_notes': None,
        'fix_unpaired_states': None,
    }
    if action not in status_map:
        return JsonResponse({'error': _('Invalid workflow action.')}, status=400)
    denial = _workflow_permission_error(action, session.project, request.user)
    if denial:
        return JsonResponse({'error': denial}, status=403)
    if action == 'fix_unpaired_states':
        fixed_count = close_open_state_events(
            session, actor=request.user, timestamp_seconds=payload.get('timestamp_seconds')
        )
        return JsonResponse(
            {
                'ok': True,
                'fixed_count': fixed_count,
                'workflow_status': session.workflow_status,
                'review_notes': session.review_notes,
            }
        )
    if action == 'save_notes':
        session.review_notes = review_notes
        session.save(update_fields=['review_notes'])
        ObservationAuditLog.objects.create(
            session=session,
            actor=request.user,
            action=ObservationAuditLog.ACTION_UPDATE,
            target_type=ObservationAuditLog.TARGET_SESSION,
            target_id=session.id,
            summary='Review notes updated.',
            payload={'review_notes': review_notes},
        )
        return JsonResponse(
            {
                'ok': True,
                'workflow_status': session.workflow_status,
                'review_notes': session.review_notes,
            }
        )
    session.workflow_status = status_map[action]
    session.review_notes = review_notes
    now = timezone.now()
    if session.workflow_status in {
        ObservationSession.STATUS_IN_REVIEW,
        ObservationSession.STATUS_VALIDATED,
    }:
        session.reviewed_by = request.user
        session.reviewed_at = now
    if session.workflow_status == ObservationSession.STATUS_LOCKED:
        session.locked_at = now
    elif action == 'unlock':
        session.locked_at = None
    session.save(
        update_fields=['workflow_status', 'review_notes', 'reviewed_by', 'reviewed_at', 'locked_at']
    )
    ObservationAuditLog.objects.create(
        session=session,
        actor=request.user,
        action=ObservationAuditLog.ACTION_STATUS,
        target_type=ObservationAuditLog.TARGET_SESSION,
        target_id=session.id,
        summary=f'Workflow changed to {session.workflow_status}.',
        payload={'workflow_status': session.workflow_status, 'review_notes': review_notes},
    )
    return JsonResponse(
        {
            'ok': True,
            'workflow_status': session.workflow_status,
            'review_notes': session.review_notes,
        }
    )


@login_required
@require_GET
def session_audit_json(request, pk: int):
    """Return the audit trail for an accessible observation."""
    session = get_accessible_session(request.user, pk)
    return JsonResponse({'audit_rows': build_audit_rows(session)})


@login_required
@ensure_csrf_cookie
@require_GET
def session_player(request, pk: int):  # pragma: no cover
    """Render the coding player with media, events and project shortcuts."""
    session = get_accessible_session(request.user, pk)
    synced_videos = list(session.video_links.select_related('video').order_by('sort_order', 'pk'))
    if not synced_videos:
        _sync_session_videos(session, [])
        synced_videos = list(
            session.video_links.select_related('video').order_by('sort_order', 'pk')
        )
    active_profile = session.effective_keyboard_profile
    return render(
        request,
        'tracker/session_player.html',
        {
            'session': session,
            'behaviors': session.project.behaviors.select_related('category').all(),
            'modifiers': session.project.modifiers.all(),
            'subjects': session.project.subjects.prefetch_related('groups').all(),
            'subject_groups': session.project.subject_groups.all(),
            'state_status': compute_state_status(session),
            'stats': build_statistics(session),
            'timeline_buckets': build_timeline_buckets(session),
            'track_rows': build_track_rows(session),
            'subject_rows': build_subject_statistics(session),
            'transition_rows': build_transition_rows(session),
            'audit_rows': build_audit_rows(session),
            'interval_rows': build_interval_rows(session),
            'integrity_report': build_integrity_report(session),
            'annotations': session.annotations.all(),
            'variable_values': session.variable_values.all(),
            'synced_videos': synced_videos,
            'can_code_session': session.project.can_edit(request.user),
            'can_review_session': session.project.can_review(request.user),
            'active_keyboard_profile': active_profile,
            'keyboard_profiles': session.project.keyboard_profiles.order_by('name'),
            'keyboard_profile_payload': {
                'behaviors': active_profile.behavior_bindings if active_profile else {},
                'modifiers': active_profile.modifier_bindings if active_profile else {},
                'subjects': active_profile.subject_bindings if active_profile else {},
            },
            'media_analysis': build_media_analysis(session),
            'segments': session.segments.select_related('assignee', 'reviewer').order_by(
                'start_seconds', 'end_seconds'
            ),
            'segment_form': ObservationSegmentForm(project=session.project),
        },
    )


def _workflow_permission_error(action, project, user):
    if action == 'submit':
        if not project.can_edit(user):
            return _('You need editor permissions to submit a session for review.')
    elif action == 'fix_unpaired_states':
        if not project.can_edit(user):
            return _('You need editor permissions to fix unpaired states.')
    else:
        if not project.can_review(user):
            return _('You need reviewer permissions to change workflow status.')
    return None
