"""Project and session visibility, permission checks and audit records."""

from __future__ import annotations

from django.core.exceptions import PermissionDenied
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from tracker.models import (
    Behavior,
    BehaviorCategory,
    Modifier,
    ObservationAuditLog,
    ObservationEvent,
    ObservationSession,
    Project,
    ProjectMembership,
    VideoAsset,
)

from .constants import FORM_METHODS


def require_form_methods(view_func):
    """Allow the GET and POST methods used by form views."""
    protected_view = csrf_protect(view_func)
    return require_http_methods(FORM_METHODS)(protected_view)  # NOSONAR


def accessible_projects_qs(user):
    """Return every project visible to the current authenticated user."""
    return (
        Project.objects.filter(Q(owner=user) | Q(collaborators=user) | Q(memberships__user=user))
        .distinct()
        .select_related('owner')
        .prefetch_related('collaborators', 'memberships__user', 'keyboard_profiles')
    )


def get_accessible_project(user, pk: int) -> Project:
    """Look up a project within the user's visible projects."""
    return get_object_or_404(accessible_projects_qs(user), pk=pk)


def project_role(user, project: Project) -> str | None:
    """Return the user's effective role in the project."""
    return project.role_for_user(user)


def _require_project_owner(user, project: Project, message: str | None = None) -> None:
    if project_role(user, project) != ProjectMembership.ROLE_OWNER:
        raise PermissionDenied(message or _('Only the project owner can update project settings.'))


def _require_project_editor(user, project: Project, message: str | None = None) -> None:
    if not project.can_edit(user):
        raise PermissionDenied(message or _('You need editor permissions for this project.'))


def _require_project_reviewer(user, project: Project, message: str | None = None) -> None:
    if not project.can_review(user):
        raise PermissionDenied(message or _('You need reviewer permissions for this project.'))


def get_owned_project(user, pk: int) -> Project:
    """Resolve a visible project and verify ownership."""
    project = get_accessible_project(user, pk)
    _require_project_owner(user, project)
    return project


def accessible_sessions_qs(user):
    """Limit observations to projects the user can access."""
    return (
        ObservationSession.objects.filter(
            Q(project__owner=user)
            | Q(project__collaborators=user)
            | Q(project__memberships__user=user)
        )
        .distinct()
        .select_related('project', 'video', 'observer', 'project__owner', 'keyboard_profile')
    )


def get_accessible_session(user, pk: int) -> ObservationSession:
    """Load a visible observation with the relations required by the player and exports."""
    session_qs = accessible_sessions_qs(user).prefetch_related(
        'project__behaviors__category',
        'project__modifiers',
        'project__categories',
        'project__subjects__groups',
        'project__subject_groups',
        'project__variable_definitions',
        'project__observation_templates',
        'project__keyboard_profiles',
        'video_links__video',
        'variable_values__definition',
        'audit_logs__actor',
        Prefetch(
            'events',
            queryset=ObservationEvent.objects.select_related(
                'behavior', 'behavior__category', 'subject'
            )
            .prefetch_related('modifiers', 'subjects')
            .order_by('timestamp_seconds', 'pk'),
        ),
        'annotations',
    )
    return get_object_or_404(session_qs, pk=pk)


def _get_owned_category(user, pk: int) -> BehaviorCategory:
    category = get_object_or_404(BehaviorCategory.objects.select_related('project'), pk=pk)
    _require_project_editor(
        user, category.project, _('You need editor permissions to manage categories.')
    )
    return category


def _get_owned_modifier(user, pk: int) -> Modifier:
    modifier = get_object_or_404(Modifier.objects.select_related('project'), pk=pk)
    _require_project_editor(
        user, modifier.project, _('You need editor permissions to manage modifiers.')
    )
    return modifier


def _get_owned_behavior(user, pk: int) -> Behavior:
    behavior = get_object_or_404(Behavior.objects.select_related('project', 'category'), pk=pk)
    _require_project_editor(
        user, behavior.project, _('You need editor permissions to manage behaviors.')
    )
    return behavior


def _get_owned_video(user, pk: int) -> VideoAsset:
    video = get_object_or_404(VideoAsset.objects.select_related('project'), pk=pk)
    _require_project_editor(user, video.project, _('You need editor permissions to manage videos.'))
    return video


def _require_editable_session(session: ObservationSession, user=None) -> None:
    if user is not None and not session.project.can_edit(user):
        raise PermissionDenied(_('You need editor permissions to modify this session.'))
    if session.is_locked_for_coding:
        raise PermissionDenied(_('This session is locked and cannot be modified.'))


def record_session_update(session, actor, *, summary, payload):
    """Attach the summary and details of a review or history change to the session."""
    return ObservationAuditLog.objects.create(
        session=session,
        actor=actor,
        action=ObservationAuditLog.ACTION_UPDATE,
        target_type=ObservationAuditLog.TARGET_SESSION,
        target_id=session.id,
        summary=summary,
        payload=payload,
    )
