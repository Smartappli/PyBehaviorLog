"""Review queues, segment assignments and review analytics."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from tracker.forms import DeleteConfirmForm, ObservationSegmentForm
from tracker.models import ObservationAuditLog, ObservationSegment, Project

from .access import (
    _require_project_reviewer,
    accessible_projects_qs,
    get_accessible_session,
    require_form_methods,
)
from .constants import (
    DELETE_CONFIRM_TEMPLATE,
)
from .downloads import write_delimited
from .release import (
    build_release_metadata,
)


def build_review_queue(user) -> dict:
    """Collect observations and segments awaiting review across accessible projects."""
    projects = accessible_projects_qs(user)
    segments = list(
        ObservationSegment.objects.filter(session__project__in=projects)
        .select_related('session', 'session__project', 'assignee', 'reviewer')
        .order_by('status', 'session__project__name', 'session__title', 'start_seconds')
    )
    outstanding = [
        segment for segment in segments if segment.status != ObservationSegment.STATUS_DONE
    ]
    assigned = [segment for segment in outstanding if segment.assignee_id == user.id]
    review = [segment for segment in outstanding if segment.reviewer_id == user.id]
    return {
        'all': segments,
        'outstanding': outstanding,
        'assigned': assigned,
        'review': review,
        'counts': {
            'all': len(segments),
            'outstanding': len(outstanding),
            'assigned': len(assigned),
            'review': len(review),
        },
    }


def _filter_review_segments(
    rows: list[ObservationSegment],
    user,
    filters,
) -> list[ObservationSegment]:
    filtered = list(rows)
    if filters['project_filter'].isdigit():
        filtered = [
            item for item in filtered if item.session.project_id == int(filters['project_filter'])
        ]

    if filters['status_filter'] == 'open':
        filtered = [item for item in filtered if item.status != ObservationSegment.STATUS_DONE]
    elif filters['status_filter'] in {
        ObservationSegment.STATUS_TODO,
        ObservationSegment.STATUS_IN_PROGRESS,
        ObservationSegment.STATUS_DONE,
    }:
        filtered = [item for item in filtered if item.status == filters['status_filter']]

    if filters['assignee_filter'] == 'me':
        filtered = [item for item in filtered if item.assignee_id == user.id]
    elif filters['assignee_filter'] == 'unassigned':
        filtered = [item for item in filtered if item.assignee_id is None]

    if filters['reviewer_filter'] == 'me':
        filtered = [item for item in filtered if item.reviewer_id == user.id]
    elif filters['reviewer_filter'] == 'unassigned':
        filtered = [item for item in filtered if item.reviewer_id is None]

    query_normalized = filters['query_filter'].strip().lower()
    if query_normalized:
        filtered = [
            item
            for item in filtered
            if query_normalized in item.title.lower()
            or query_normalized in item.session.title.lower()
            or query_normalized in item.session.project.name.lower()
        ]

    return filtered


def _review_queue_project_choices(queue_rows: list[ObservationSegment]) -> list[Project]:
    by_id: dict[int, Project] = {}
    for item in queue_rows:
        by_id[item.session.project_id] = item.session.project
    return sorted(by_id.values(), key=lambda project: project.name.lower())


@login_required
@require_GET
def review_queue(request):  # pragma: no cover
    """Render the filtered review queue and its assignment choices."""
    queue = build_review_queue(request.user)
    filter_name = request.GET.get('filter', 'assigned')
    rows = list(queue.get(filter_name, queue['assigned'] if request.user.is_authenticated else []))
    filters = _review_filters(request.GET)

    rows = _filter_review_segments(
        rows,
        request.user,
        filters,
    )

    projects = _review_queue_project_choices(queue['all'])
    return render(
        request,
        'tracker/review_queue.html',
        {
            'queue': queue,
            'rows': rows,
            'active_filter': filter_name,
            **filters,
            'projects': projects,
            'release': build_release_metadata(),
        },
    )


@login_required
@require_GET
def review_queue_export_segment_analytics_csv(request):
    """Export the filtered review segments and their assignees as CSV."""
    queue = build_review_queue(request.user)
    filter_name = request.GET.get('filter', 'all').strip() or 'all'
    filters = _review_filters(request.GET)
    rows = list(queue.get(filter_name, queue['all']))
    segments = _filter_review_segments(
        rows,
        request.user,
        filters,
    )
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="review_segment_analytics.csv"'
    write_delimited(
        response,
        [
            'project',
            'session',
            'segment',
            'status',
            'start_seconds',
            'end_seconds',
            'duration_seconds',
            'assignee',
            'reviewer',
            'notes',
        ],
        (
            [
                item.session.project.name,
                item.session.title,
                item.title,
                item.status,
                item.start_seconds,
                item.end_seconds,
                item.duration_seconds,
                item.assignee.username if item.assignee else '',
                item.reviewer.username if item.reviewer else '',
                item.notes,
            ]
            for item in segments
        ),
    )
    return response


@login_required
@require_POST
def segment_batch_assign(request, pk: int):  # pragma: no cover
    """Apply assignment and review changes to selected segments of one session."""
    session = get_accessible_session(request.user, pk)
    _require_project_reviewer(request.user, session.project)
    segment_ids = [value for value in request.POST.getlist('segment_ids') if value.isdigit()]
    if not segment_ids:
        messages.error(request, _('Select at least one review segment.'))
        return redirect(session)

    segments = list(session.segments.filter(pk__in=segment_ids))
    if not segments:
        messages.error(request, _('No matching review segments found.'))
        return redirect(session)

    member_ids = set(session.project.memberships.values_list('user_id', flat=True)) | {
        session.project.owner_id
    }

    assignee_value = request.POST.get('assignee')
    reviewer_value = request.POST.get('reviewer')
    status_value = request.POST.get('status')

    if assignee_value and (not assignee_value.isdigit() or int(assignee_value) not in member_ids):
        messages.error(request, _('Invalid assignee.'))
        return redirect(session)
    if reviewer_value and (not reviewer_value.isdigit() or int(reviewer_value) not in member_ids):
        messages.error(request, _('Invalid reviewer.'))
        return redirect(session)
    if status_value and status_value not in {
        ObservationSegment.STATUS_TODO,
        ObservationSegment.STATUS_IN_PROGRESS,
        ObservationSegment.STATUS_DONE,
    }:
        messages.error(request, _('Invalid segment status.'))
        return redirect(session)

    assignee_id = int(assignee_value) if assignee_value else None
    reviewer_id = int(reviewer_value) if reviewer_value else None
    update_assignee = request.POST.get('set_assignee') == '1'
    update_reviewer = request.POST.get('set_reviewer') == '1'
    update_status = request.POST.get('set_status') == '1'

    updated_count = 0
    for item in segments:
        changed = False
        if update_assignee and item.assignee_id != assignee_id:
            item.assignee_id = assignee_id
            changed = True
        if update_reviewer and item.reviewer_id != reviewer_id:
            item.reviewer_id = reviewer_id
            changed = True
        if update_status and item.status != status_value:
            item.status = status_value
            changed = True
        if changed:
            item.save(update_fields=['assignee', 'reviewer', 'status', 'updated_at'])
            updated_count += 1

    if updated_count:
        ObservationAuditLog.objects.create(
            session=session,
            actor=request.user,
            action=ObservationAuditLog.ACTION_UPDATE,
            target_type=ObservationAuditLog.TARGET_SESSION,
            target_id=session.id,
            summary=f'Batch-updated {updated_count} review segments.',
            payload={
                'segment_ids': [item.id for item in segments],
                'updated_count': updated_count,
                'set_assignee': update_assignee,
                'set_reviewer': update_reviewer,
                'set_status': update_status,
            },
        )
        messages.success(request, _('Review segments updated.'))
    else:
        messages.info(request, _('No segment values changed.'))
    return redirect(session)


@login_required
@require_form_methods
def segment_create(request, pk: int):  # pragma: no cover
    """Add the segment for the selected session."""
    session = get_accessible_session(request.user, pk)
    _require_project_reviewer(request.user, session.project)
    form = ObservationSegmentForm(request.POST or None, project=session.project)
    if request.method == 'POST' and form.is_valid():
        segment = form.save(commit=False)
        segment.session = session
        segment.save()
        ObservationAuditLog.objects.create(
            session=session,
            actor=request.user,
            action=ObservationAuditLog.ACTION_CREATE,
            target_type=ObservationAuditLog.TARGET_SESSION,
            target_id=segment.id,
            summary=f'Created segment {segment.title}.',
            payload={'segment_id': segment.id, 'title': segment.title},
        )
        messages.success(request, _('Review segment created.'))
        return redirect(session)
    return render(
        request,
        'tracker/segment_form.html',
        {'form': form, 'session': session, 'project': session.project, 'mode': 'create'},
    )


@login_required
@require_form_methods
def segment_update(request, pk: int):  # pragma: no cover
    """Edit the segment for the selected session."""
    segment = get_object_or_404(
        ObservationSegment.objects.select_related('session__project'), pk=pk
    )
    session = get_accessible_session(request.user, segment.session_id)
    _require_project_reviewer(request.user, session.project)
    form = ObservationSegmentForm(request.POST or None, instance=segment, project=session.project)
    if request.method == 'POST' and form.is_valid():
        form.save()
        ObservationAuditLog.objects.create(
            session=session,
            actor=request.user,
            action=ObservationAuditLog.ACTION_UPDATE,
            target_type=ObservationAuditLog.TARGET_SESSION,
            target_id=segment.id,
            summary=f'Updated segment {segment.title}.',
            payload={'segment_id': segment.id, 'title': segment.title},
        )
        messages.success(request, _('Review segment updated.'))
        return redirect(session)
    return render(
        request,
        'tracker/segment_form.html',
        {
            'form': form,
            'session': session,
            'project': session.project,
            'mode': 'update',
            'segment': segment,
        },
    )


@login_required
@require_form_methods
def segment_delete(request, pk: int):  # pragma: no cover
    """Confirm removal of the segment for the selected session."""
    segment = get_object_or_404(
        ObservationSegment.objects.select_related('session__project'), pk=pk
    )
    session = get_accessible_session(request.user, segment.session_id)
    _require_project_reviewer(request.user, session.project)
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        title = segment.title
        segment.delete()
        ObservationAuditLog.objects.create(
            session=session,
            actor=request.user,
            action=ObservationAuditLog.ACTION_DELETE,
            target_type=ObservationAuditLog.TARGET_SESSION,
            target_id=None,
            summary=f'Deleted segment {title}.',
            payload={'title': title},
        )
        messages.success(request, _('Review segment deleted.'))
        return redirect(session)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {'form': form, 'object_name': segment.title, 'cancel_url': session.get_absolute_url()},
    )


def _review_filters(query):
    return {
        'project_filter': query.get('project', '').strip(),
        'status_filter': query.get('status', '').strip(),
        'assignee_filter': query.get('assignee', '').strip(),
        'reviewer_filter': query.get('reviewer', '').strip(),
        'query_filter': query.get('q', '').strip(),
    }
