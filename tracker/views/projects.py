"""Project creation, setup, cloning and import views."""

from __future__ import annotations

import json

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from tracker.forms import (
    EthogramImportForm,
    KeyboardProfileForm,
    ProjectBORISImportForm,
    ProjectCloneForm,
    ProjectForm,
    ProjectImportCreateForm,
    ProjectMembershipForm,
    ProjectSettingsForm,
    SignUpForm,
)
from tracker.models import ObservationSegment, Project, ProjectMembership

from .access import (
    accessible_projects_qs,
    get_accessible_project,
    get_accessible_session,
    get_owned_project,
    project_role,
    require_form_methods,
)
from .cloning import (
    clone_project,
)
from .ethograms import (
    import_ethogram_payload,
)
from .project_import import (
    import_project_payload,
    load_project_import_payload,
)
from .project_statistics import (
    build_agreement_analysis,
    build_project_statistics,
)
from .release import (
    build_release_metadata,
)
from .review import (
    build_review_queue,
)


@require_form_methods
def signup(request):  # pragma: no cover
    """Register a new user and start an authenticated session."""
    if request.user.is_authenticated:
        return redirect('tracker:home')

    form = SignUpForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, _('Account created successfully.'))
        return redirect('tracker:home')
    return render(request, 'registration/signup.html', {'form': form})


@login_required
@require_form_methods
def project_import_create(request):  # pragma: no cover
    """Create a project from a validated project bundle or BORIS document."""
    form = ProjectImportCreateForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        uploaded = form.cleaned_data['file']
        import_sessions = form.cleaned_data['import_sessions']
        create_live_sessions = form.cleaned_data['create_live_sessions']
        try:
            payload, bundled_sessions = load_project_import_payload(uploaded)
            inferred_name = (
                (payload.get('project') or {}).get('name')
                or payload.get('project_name')
                or payload.get('name')
                or _('Imported project')
            )
            inferred_description = (
                (payload.get('project') or {}).get('description')
                or payload.get('project_description')
                or payload.get('description')
                or ''
            )
            project_name = (form.cleaned_data['name'] or inferred_name).strip()[:200] or _(
                'Imported project'
            )
            project_description = (form.cleaned_data['description'] or inferred_description).strip()
            if Project.objects.filter(owner=request.user, name=project_name).exists():
                form.add_error('name', _('You already have a project with this name.'))
            else:
                with transaction.atomic():
                    project = Project.objects.create(
                        owner=request.user,
                        name=project_name,
                        description=project_description,
                    )
                    ProjectMembership.objects.update_or_create(
                        project=project,
                        user=request.user,
                        defaults={'role': ProjectMembership.ROLE_OWNER},
                    )
                    import_project_payload(
                        project,
                        payload,
                        actor=request.user,
                        import_sessions=import_sessions,
                        create_live_sessions=create_live_sessions,
                        bundled_sessions=bundled_sessions,
                    )
                messages.success(request, _('Project created from import package.'))
                return redirect(project)
        except ValueError as exc:
            messages.error(request, str(exc))
    return render(request, 'tracker/project_import_create.html', {'form': form})


@login_required
@require_form_methods
def project_clone(request, pk: int):  # pragma: no cover
    """Copy the selected resources and observations into a new project."""
    source = get_owned_project(request.user, pk)
    initial = {
        'name': _('%(name)s copy') % {'name': source.name},
        'description': source.description,
        'include_sessions': True,
        'include_videos': True,
    }
    form = ProjectCloneForm(request.POST or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        if Project.objects.filter(owner=request.user, name=form.cleaned_data['name']).exists():
            form.add_error('name', _('You already have a project with this name.'))
        else:
            cloned = clone_project(
                source,
                owner=request.user,
                name=form.cleaned_data['name'],
                description=form.cleaned_data['description'],
                include_sessions=form.cleaned_data['include_sessions'],
                include_videos=form.cleaned_data['include_videos'],
            )
            messages.success(request, _('Project cloned successfully.'))
            return redirect(cloned)
    return render(request, 'tracker/project_clone_form.html', {'form': form, 'project': source})


@login_required
@require_GET
def home(request):  # pragma: no cover
    """Show the projects and observations available to the current user."""
    projects = list(
        accessible_projects_qs(request.user).prefetch_related(
            'categories',
            'modifiers',
            'behaviors',
            'videos',
            'sessions__video',
            'sessions__video_links',
            'memberships__user',
        )
    )
    for project in projects:
        project.current_role = project.role_for_user(request.user)
    return render(
        request,
        'tracker/home.html',
        {
            'projects': projects,
            'release': build_release_metadata(),
            'review_queue': build_review_queue(request.user),
        },
    )


@login_required
@require_form_methods
def project_create(request):  # pragma: no cover
    """Create a project owned by the authenticated user."""
    form = ProjectForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        project = form.save(commit=False)
        project.owner = request.user
        project.save()
        ProjectMembership.objects.update_or_create(
            project=project,
            user=request.user,
            defaults={'role': ProjectMembership.ROLE_OWNER},
        )
        messages.success(request, _('Project created successfully.'))
        return redirect(project)
    return render(request, 'tracker/project_form.html', {'form': form})


@login_required
@require_form_methods
def project_update(request, pk: int):  # pragma: no cover
    """Edit the settings of a project owned by the current user."""
    project = get_owned_project(request.user, pk)
    form = ProjectSettingsForm(request.POST or None, instance=project)
    membership_form = ProjectMembershipForm(project=project)
    keyboard_form = KeyboardProfileForm()
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _('Project settings updated.'))
        return redirect(project)
    memberships = project.memberships.select_related('user').order_by('role', 'user__username')
    return render(
        request,
        'tracker/project_settings.html',
        {
            'form': form,
            'project': project,
            'membership_form': membership_form,
            'memberships': memberships,
            'keyboard_form': keyboard_form,
            'keyboard_profiles': project.keyboard_profiles.order_by('name'),
        },
    )


@login_required
@require_GET
def project_detail(request, pk: int):  # pragma: no cover
    """Show a project's coding resources and observations."""
    project = get_accessible_project(request.user, pk)
    project = (
        accessible_projects_qs(request.user)
        .prefetch_related(
            'categories',
            'modifiers',
            'behaviors__category',
            'videos',
            'sessions__video',
            'sessions__video_links',
            'subjects__groups',
            'subject_groups',
            'variable_definitions',
            'observation_templates',
            'memberships__user',
            'keyboard_profiles',
        )
        .get(pk=project.pk)
    )
    analytics = build_project_statistics(project)
    return render(
        request,
        'tracker/project_detail.html',
        {
            'project': project,
            'is_owner': project.owner_id == request.user.id,
            'current_role': project_role(request.user, project),
            'can_edit_project': project.can_edit(request.user),
            'can_review_project': project.can_review(request.user),
            'can_manage_members': project.can_manage_members(request.user),
            'analytics': analytics,
            'memberships': project.memberships.select_related('user').order_by(
                'role', 'user__username'
            ),
            'keyboard_profiles': project.keyboard_profiles.order_by('name'),
            'open_segments': ObservationSegment.objects.filter(session__project=project)
            .exclude(status=ObservationSegment.STATUS_DONE)
            .select_related('session', 'assignee', 'reviewer')
            .order_by('session__title', 'start_seconds')[:12],
        },
    )


@login_required
@require_GET
def project_analytics(request, pk: int):  # pragma: no cover
    """Show aggregate statistics and agreement for a project."""
    project = get_accessible_project(request.user, pk)
    analytics = build_project_statistics(project)
    agreement = None
    comparison_session_id = request.GET.get('comparison_session')
    reference_session_id = request.GET.get('reference_session')
    if reference_session_id and comparison_session_id:
        reference_session = get_accessible_session(request.user, int(reference_session_id))
        comparison_session = get_accessible_session(request.user, int(comparison_session_id))
        if (
            reference_session.project_id == project.pk
            and comparison_session.project_id == project.pk
        ):
            agreement = build_agreement_analysis(reference_session, comparison_session)
    return render(
        request,
        'tracker/project_analytics.html',
        {
            'project': project,
            'analytics': analytics,
            'agreement': agreement,
            'session_options': project.sessions.order_by('title'),
            'reference_session_id': reference_session_id,
            'comparison_session_id': comparison_session_id,
        },
    )


@login_required
@require_form_methods
def project_import_ethogram(request, pk: int):  # pragma: no cover
    """Import coding definitions into the selected project."""
    project = get_owned_project(request.user, pk)
    form = EthogramImportForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        uploaded = form.cleaned_data['file']
        replace_existing = form.cleaned_data['replace_existing']
        try:
            payload = json.loads(uploaded.read().decode('utf-8'))
            category_count, modifier_count, behavior_count = import_ethogram_payload(
                project, payload, replace_existing=replace_existing
            )
        except (UnicodeDecodeError, json.JSONDecodeError):
            messages.error(request, _('The uploaded file is not valid JSON.'))
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                _(
                    'Import complete. New categories: %(categories)s, modifiers: %(modifiers)s, behaviors: %(behaviors)s.'
                )
                % {
                    'categories': category_count,
                    'modifiers': modifier_count,
                    'behaviors': behavior_count,
                },
            )
            return redirect(project)
    return render(request, 'tracker/ethogram_import.html', {'form': form, 'project': project})


@login_required
@require_form_methods
def project_import_boris_json(request, pk: int):  # pragma: no cover
    """Restore a BORIS project and summarize the imported resources."""
    project = get_owned_project(request.user, pk)
    form = ProjectBORISImportForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        uploaded = form.cleaned_data['file']
        import_sessions = form.cleaned_data['import_sessions']
        create_live_sessions = form.cleaned_data['create_live_sessions']
        try:
            payload, bundled_sessions = load_project_import_payload(uploaded)
            summary = import_project_payload(
                project,
                payload,
                actor=request.user,
                import_sessions=import_sessions,
                create_live_sessions=create_live_sessions,
                bundled_sessions=bundled_sessions,
            )
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request,
                _(
                    'Project import complete. Categories: %(categories)s, modifiers: %(modifiers)s, behaviors: %(behaviors)s, subject groups: %(subject_groups)s, subjects: %(subjects)s, variables: %(variables)s, templates: %(templates)s, sessions: %(sessions)s.'
                )
                % {
                    'categories': summary['categories_created'],
                    'modifiers': summary['modifiers_created'],
                    'behaviors': summary['behaviors_created'],
                    'subject_groups': summary['subject_groups_created'],
                    'subjects': summary['subjects_created'],
                    'variables': summary['variables_created'],
                    'templates': summary['templates_created'],
                    'sessions': summary['sessions_imported'],
                },
            )
            return redirect(project)
    return render(
        request,
        'tracker/project_boris_import.html',
        {'form': form, 'project': project},
    )
