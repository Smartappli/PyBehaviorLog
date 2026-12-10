"""Manage project membership, templates, behaviors, subjects and media."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _

from tracker.forms import (
    BehaviorCategoryForm,
    BehaviorForm,
    DeleteConfirmForm,
    IndependentVariableDefinitionForm,
    KeyboardProfileForm,
    ModifierForm,
    ObservationTemplateForm,
    ProjectMembershipForm,
    SubjectForm,
    SubjectGroupForm,
    VideoAssetForm,
)
from tracker.models import (
    IndependentVariableDefinition,
    KeyboardProfile,
    ObservationTemplate,
    ProjectMembership,
    Subject,
    SubjectGroup,
)

from .access import (
    _get_owned_behavior,
    _get_owned_category,
    _get_owned_modifier,
    _get_owned_video,
    _require_project_editor,
    _require_project_owner,
    get_accessible_project,
    get_owned_project,
    require_form_methods,
)
from .constants import (
    DELETE_CONFIRM_TEMPLATE,
    PROJECT_UPDATE_ROUTE,
)
from .project_statistics import (
    build_keyboard_profile_payload,
)


@login_required
@require_form_methods
def project_membership_create(request, pk: int):  # pragma: no cover
    """Add the project membership for the selected project."""
    project = get_owned_project(request.user, pk)
    form = ProjectMembershipForm(request.POST or None, project=project)
    if request.method == 'POST' and form.is_valid():
        membership = form.save(commit=False)
        membership.project = project
        membership.save()
        messages.success(request, _('Project membership added.'))
        return redirect(PROJECT_UPDATE_ROUTE, pk=project.pk)
    return render(
        request,
        'tracker/project_membership_form.html',
        {'form': form, 'project': project, 'mode': 'create'},
    )


@login_required
@require_form_methods
def project_membership_update(request, pk: int):  # pragma: no cover
    """Edit the project membership for the selected project."""
    membership = get_object_or_404(
        ProjectMembership.objects.select_related('project', 'user'), pk=pk
    )
    _require_project_owner(request.user, membership.project)
    form = ProjectMembershipForm(
        request.POST or None, instance=membership, project=membership.project
    )
    form.fields['user'].disabled = True
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _('Project membership updated.'))
        return redirect(PROJECT_UPDATE_ROUTE, pk=membership.project.pk)
    return render(
        request,
        'tracker/project_membership_form.html',
        {'form': form, 'project': membership.project, 'membership': membership, 'mode': 'update'},
    )


@login_required
@require_form_methods
def project_membership_delete(request, pk: int):  # pragma: no cover
    """Confirm removal of the project membership for the selected project."""
    membership = get_object_or_404(
        ProjectMembership.objects.select_related('project', 'user'), pk=pk
    )
    _require_project_owner(request.user, membership.project)
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        project = membership.project
        membership.delete()
        messages.success(request, _('Project membership deleted.'))
        return redirect(PROJECT_UPDATE_ROUTE, pk=project.pk)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {
            'form': form,
            'object_label': f'the membership for “{membership.user.username}”',
            'project': membership.project,
        },
    )


@login_required
@require_form_methods
def keyboard_profile_create(request, pk: int):  # pragma: no cover
    """Add the keyboard profile for the selected project."""
    project = get_owned_project(request.user, pk)
    form = KeyboardProfileForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        profile = form.save(commit=False)
        profile.project = project
        snapshot = build_keyboard_profile_payload(project)
        profile.behavior_bindings = snapshot['behavior_bindings']
        profile.modifier_bindings = snapshot['modifier_bindings']
        profile.subject_bindings = snapshot['subject_bindings']
        profile.save()
        messages.success(request, _('Keyboard profile created from the current project bindings.'))
        return redirect(PROJECT_UPDATE_ROUTE, pk=project.pk)
    return render(
        request,
        'tracker/keyboard_profile_form.html',
        {'form': form, 'project': project, 'mode': 'create'},
    )


@login_required
@require_form_methods
def keyboard_profile_update(request, pk: int):  # pragma: no cover
    """Edit the keyboard profile for the selected project."""
    profile = get_object_or_404(KeyboardProfile.objects.select_related('project'), pk=pk)
    _require_project_owner(request.user, profile.project)
    form = KeyboardProfileForm(request.POST or None, instance=profile)
    if request.method == 'POST' and form.is_valid():
        profile = form.save(commit=False)
        snapshot = build_keyboard_profile_payload(profile.project)
        profile.behavior_bindings = snapshot['behavior_bindings']
        profile.modifier_bindings = snapshot['modifier_bindings']
        profile.subject_bindings = snapshot['subject_bindings']
        profile.save()
        messages.success(
            request, _('Keyboard profile refreshed from the current project bindings.')
        )
        return redirect(PROJECT_UPDATE_ROUTE, pk=profile.project.pk)
    return render(
        request,
        'tracker/keyboard_profile_form.html',
        {'form': form, 'project': profile.project, 'profile': profile, 'mode': 'update'},
    )


@login_required
@require_form_methods
def keyboard_profile_delete(request, pk: int):  # pragma: no cover
    """Confirm removal of the keyboard profile for the selected project."""
    profile = get_object_or_404(KeyboardProfile.objects.select_related('project'), pk=pk)
    _require_project_owner(request.user, profile.project)
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        project = profile.project
        profile.delete()
        messages.success(request, _('Keyboard profile deleted.'))
        return redirect(PROJECT_UPDATE_ROUTE, pk=project.pk)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {
            'form': form,
            'object_label': f'the keyboard profile “{profile.name}”',
            'project': profile.project,
        },
    )


@login_required
@require_form_methods
def category_create(request, pk: int):  # pragma: no cover
    """Add the category for the selected project."""
    project = get_accessible_project(request.user, pk)
    _require_project_editor(request.user, project)
    form = BehaviorCategoryForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        category = form.save(commit=False)
        category.project = project
        category.save()
        messages.success(request, _('Category created.'))
        return redirect(project)
    return render(
        request, 'tracker/category_form.html', {'form': form, 'project': project, 'mode': 'create'}
    )


@login_required
@require_form_methods
def category_update(request, pk: int):  # pragma: no cover
    """Edit the category for the selected project."""
    category = _get_owned_category(request.user, pk)
    form = BehaviorCategoryForm(request.POST or None, instance=category)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _('Category updated.'))
        return redirect(category.project)
    return render(
        request,
        'tracker/category_form.html',
        {'form': form, 'project': category.project, 'mode': 'update', 'object': category},
    )


@login_required
@require_form_methods
def category_delete(request, pk: int):  # pragma: no cover
    """Confirm removal of the category for the selected project."""
    category = _get_owned_category(request.user, pk)
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        project = category.project
        category.delete()
        messages.success(request, _('Category deleted.'))
        return redirect(project)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {
            'form': form,
            'object_label': f'the category “{category.name}”',
            'project': category.project,
        },
    )


@login_required
@require_form_methods
def modifier_create(request, pk: int):  # pragma: no cover
    """Add the modifier for the selected project."""
    project = get_accessible_project(request.user, pk)
    _require_project_editor(request.user, project)
    form = ModifierForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        modifier = form.save(commit=False)
        modifier.project = project
        modifier.save()
        messages.success(request, _('Modifier created.'))
        return redirect(project)
    return render(
        request, 'tracker/modifier_form.html', {'form': form, 'project': project, 'mode': 'create'}
    )


@login_required
@require_form_methods
def modifier_update(request, pk: int):  # pragma: no cover
    """Edit the modifier for the selected project."""
    modifier = _get_owned_modifier(request.user, pk)
    form = ModifierForm(request.POST or None, instance=modifier)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _('Modifier updated.'))
        return redirect(modifier.project)
    return render(
        request,
        'tracker/modifier_form.html',
        {'form': form, 'project': modifier.project, 'mode': 'update', 'object': modifier},
    )


@login_required
@require_form_methods
def modifier_delete(request, pk: int):  # pragma: no cover
    """Confirm removal of the modifier for the selected project."""
    modifier = _get_owned_modifier(request.user, pk)
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        project = modifier.project
        modifier.delete()
        messages.success(request, _('Modifier deleted.'))
        return redirect(project)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {
            'form': form,
            'object_label': f'the modifier “{modifier.name}”',
            'project': modifier.project,
        },
    )


@login_required
@require_form_methods
def subject_group_create(request, pk: int):  # pragma: no cover
    """Add the subject group for the selected project."""
    project = get_accessible_project(request.user, pk)
    _require_project_editor(request.user, project)
    form = SubjectGroupForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        group = form.save(commit=False)
        group.project = project
        group.save()
        messages.success(request, _('Subject group created.'))
        return redirect(project)
    return render(
        request,
        'tracker/subject_group_form.html',
        {'form': form, 'project': project, 'mode': 'create'},
    )


@login_required
@require_form_methods
def subject_group_update(request, pk: int):  # pragma: no cover
    """Edit the subject group for the selected project."""
    group = get_object_or_404(SubjectGroup.objects.select_related('project'), pk=pk)
    _require_project_editor(
        request.user, group.project, _('You need editor permissions to edit subject groups.')
    )
    form = SubjectGroupForm(request.POST or None, instance=group)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _('Subject group updated.'))
        return redirect(group.project)
    return render(
        request,
        'tracker/subject_group_form.html',
        {'form': form, 'project': group.project, 'mode': 'update', 'object': group},
    )


@login_required
@require_form_methods
def subject_group_delete(request, pk: int):  # pragma: no cover
    """Confirm removal of the subject group for the selected project."""
    group = get_object_or_404(SubjectGroup.objects.select_related('project'), pk=pk)
    _require_project_editor(
        request.user, group.project, _('You need editor permissions to delete subject groups.')
    )
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid() and form.cleaned_data['confirm']:
        project = group.project
        group.delete()
        messages.success(request, _('Subject group deleted.'))
        return redirect(project)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {
            'form': form,
            'object_label': f'the subject group “{group.name}”',
            'project': group.project,
        },
    )


@login_required
@require_form_methods
def subject_create(request, pk: int):  # pragma: no cover
    """Add the subject for the selected project."""
    project = get_accessible_project(request.user, pk)
    _require_project_editor(request.user, project)
    form = SubjectForm(request.POST or None, project=project)
    if request.method == 'POST' and form.is_valid():
        subject = form.save(commit=False)
        subject.project = project
        subject.save()
        form.save_m2m()
        messages.success(request, _('Subject created.'))
        return redirect(project)
    return render(
        request, 'tracker/subject_form.html', {'form': form, 'project': project, 'mode': 'create'}
    )


@login_required
@require_form_methods
def subject_update(request, pk: int):  # pragma: no cover
    """Edit the subject for the selected project."""
    subject = get_object_or_404(Subject.objects.select_related('project'), pk=pk)
    _require_project_editor(
        request.user, subject.project, _('You need editor permissions to edit subjects.')
    )
    form = SubjectForm(request.POST or None, instance=subject, project=subject.project)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _('Subject updated.'))
        return redirect(subject.project)
    return render(
        request,
        'tracker/subject_form.html',
        {'form': form, 'project': subject.project, 'mode': 'update', 'object': subject},
    )


@login_required
@require_form_methods
def subject_delete(request, pk: int):  # pragma: no cover
    """Confirm removal of the subject for the selected project."""
    subject = get_object_or_404(Subject.objects.select_related('project'), pk=pk)
    _require_project_editor(
        request.user, subject.project, _('You need editor permissions to delete subjects.')
    )
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid() and form.cleaned_data['confirm']:
        project = subject.project
        subject.delete()
        messages.success(request, _('Subject deleted.'))
        return redirect(project)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {'form': form, 'object_label': f'the subject “{subject.name}”', 'project': subject.project},
    )


@login_required
@require_form_methods
def independent_variable_create(request, pk: int):  # pragma: no cover
    """Add the independent variable for the selected project."""
    project = get_accessible_project(request.user, pk)
    _require_project_editor(request.user, project)
    form = IndependentVariableDefinitionForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        item = form.save(commit=False)
        item.project = project
        item.save()
        messages.success(request, _('Independent variable created.'))
        return redirect(project)
    return render(
        request,
        'tracker/independent_variable_form.html',
        {'form': form, 'project': project, 'mode': 'create'},
    )


@login_required
@require_form_methods
def independent_variable_update(request, pk: int):  # pragma: no cover
    """Edit the independent variable for the selected project."""
    definition = get_object_or_404(
        IndependentVariableDefinition.objects.select_related('project'), pk=pk
    )
    _require_project_editor(
        request.user,
        definition.project,
        _('You need editor permissions to edit independent variables.'),
    )
    form = IndependentVariableDefinitionForm(request.POST or None, instance=definition)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _('Independent variable updated.'))
        return redirect(definition.project)
    return render(
        request,
        'tracker/independent_variable_form.html',
        {'form': form, 'project': definition.project, 'mode': 'update', 'object': definition},
    )


@login_required
@require_form_methods
def independent_variable_delete(request, pk: int):  # pragma: no cover
    """Confirm removal of the independent variable for the selected project."""
    definition = get_object_or_404(
        IndependentVariableDefinition.objects.select_related('project'), pk=pk
    )
    _require_project_editor(
        request.user,
        definition.project,
        _('You need editor permissions to delete independent variables.'),
    )
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid() and form.cleaned_data['confirm']:
        project = definition.project
        definition.delete()
        messages.success(request, _('Independent variable deleted.'))
        return redirect(project)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {
            'form': form,
            'object_label': f'the independent variable “{definition.label}”',
            'project': definition.project,
        },
    )


@login_required
@require_form_methods
def observation_template_create(request, pk: int):  # pragma: no cover
    """Add the observation template for the selected project."""
    project = get_accessible_project(request.user, pk)
    _require_project_editor(request.user, project)
    form = ObservationTemplateForm(request.POST or None, project=project)
    if request.method == 'POST' and form.is_valid():
        template = form.save(commit=False)
        template.project = project
        template.save()
        form.save_m2m()
        messages.success(request, _('Observation template created.'))
        return redirect(project)
    return render(
        request,
        'tracker/observation_template_form.html',
        {'form': form, 'project': project, 'mode': 'create'},
    )


@login_required
@require_form_methods
def observation_template_update(request, pk: int):  # pragma: no cover
    """Edit the observation template for the selected project."""
    template = get_object_or_404(ObservationTemplate.objects.select_related('project'), pk=pk)
    _require_project_editor(
        request.user,
        template.project,
        _('You need editor permissions to edit observation templates.'),
    )
    form = ObservationTemplateForm(
        request.POST or None, instance=template, project=template.project
    )
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _('Observation template updated.'))
        return redirect(template.project)
    return render(
        request,
        'tracker/observation_template_form.html',
        {'form': form, 'project': template.project, 'mode': 'update', 'object': template},
    )


@login_required
@require_form_methods
def observation_template_delete(request, pk: int):  # pragma: no cover
    """Confirm removal of the observation template for the selected project."""
    template = get_object_or_404(ObservationTemplate.objects.select_related('project'), pk=pk)
    _require_project_editor(
        request.user,
        template.project,
        _('You need editor permissions to delete observation templates.'),
    )
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid() and form.cleaned_data['confirm']:
        project = template.project
        template.delete()
        messages.success(request, _('Observation template deleted.'))
        return redirect(project)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {
            'form': form,
            'object_label': f'the observation template “{template.name}”',
            'project': template.project,
        },
    )


@login_required
@require_form_methods
def behavior_create(request, pk: int):  # pragma: no cover
    """Add the behavior for the selected project."""
    project = get_accessible_project(request.user, pk)
    _require_project_editor(request.user, project)
    form = BehaviorForm(request.POST or None, project=project)
    if request.method == 'POST' and form.is_valid():
        behavior = form.save(commit=False)
        behavior.project = project
        behavior.save()
        messages.success(request, _('Behavior created.'))
        return redirect(project)
    return render(
        request, 'tracker/behavior_form.html', {'form': form, 'project': project, 'mode': 'create'}
    )


@login_required
@require_form_methods
def behavior_update(request, pk: int):  # pragma: no cover
    """Edit the behavior for the selected project."""
    behavior = _get_owned_behavior(request.user, pk)
    form = BehaviorForm(request.POST or None, instance=behavior, project=behavior.project)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, _('Behavior updated.'))
        return redirect(behavior.project)
    return render(
        request,
        'tracker/behavior_form.html',
        {'form': form, 'project': behavior.project, 'mode': 'update', 'object': behavior},
    )


@login_required
@require_form_methods
def behavior_delete(request, pk: int):  # pragma: no cover
    """Confirm removal of the behavior for the selected project."""
    behavior = _get_owned_behavior(request.user, pk)
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        project = behavior.project
        behavior.delete()
        messages.success(request, _('Behavior deleted.'))
        return redirect(project)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {
            'form': form,
            'object_label': f'the behavior “{behavior.name}”',
            'project': behavior.project,
        },
    )


@login_required
@require_form_methods
def video_create(request, pk: int):  # pragma: no cover
    """Add the video for the selected project."""
    project = get_accessible_project(request.user, pk)
    _require_project_editor(request.user, project)
    form = VideoAssetForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        video = form.save(commit=False)
        video.project = project
        video.save()
        messages.success(request, _('Video added.'))
        return redirect(project)
    return render(
        request, 'tracker/video_form.html', {'form': form, 'project': project, 'mode': 'create'}
    )


@login_required
@require_form_methods
def video_update(request, pk: int):  # pragma: no cover
    """Edit the video for the selected project."""
    video = _get_owned_video(request.user, pk)
    form = VideoAssetForm(request.POST or None, request.FILES or None, instance=video)
    if request.method == 'POST' and form.is_valid():
        video = form.save(commit=False)
        video.save()
        messages.success(request, _('Video updated.'))
        return redirect(video.project)
    return render(
        request,
        'tracker/video_form.html',
        {'form': form, 'project': video.project, 'mode': 'update', 'object': video},
    )


@login_required
@require_form_methods
def video_delete(request, pk: int):  # pragma: no cover
    """Confirm removal of the video for the selected project."""
    video = _get_owned_video(request.user, pk)
    if video.sessions.exists() or video.session_links.exists():
        messages.error(request, _('This video is still linked to one or more sessions.'))
        return redirect(video.project)
    form = DeleteConfirmForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        project = video.project
        video.delete()
        messages.success(request, _('Video deleted.'))
        return redirect(project)
    return render(
        request,
        DELETE_CONFIRM_TEMPLATE,
        {'form': form, 'object_label': f'the video “{video.title}”', 'project': video.project},
    )
