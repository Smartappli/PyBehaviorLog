"""Copy coding resources and observations into a new project."""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction

from tracker.models import (
    Behavior,
    BehaviorCategory,
    IndependentVariableDefinition,
    KeyboardProfile,
    Modifier,
    ObservationEvent,
    ObservationSegment,
    ObservationSession,
    ObservationTemplate,
    ObservationVariableValue,
    Project,
    ProjectMembership,
    SessionAnnotation,
    SessionVideoLink,
    Subject,
    SubjectGroup,
    VideoAsset,
)


@dataclass
class _ClonedResources:
    """Map original keys to the resources referenced by cloned sessions."""

    behaviors: dict
    modifiers: dict
    subjects: dict
    variables: dict
    profiles: dict
    videos: dict


# Keep the public calling convention for scripts using tracker.views.
def clone_project(  # pylint: disable=too-many-arguments
    source: Project,
    *,
    owner,
    name: str,
    description: str = '',
    include_sessions: bool = True,
    include_videos: bool = True,
) -> Project:
    """Clone a project and its coding resources into a new owner-owned project."""
    with transaction.atomic():
        cloned = Project.objects.create(owner=owner, name=name, description=description)
        ProjectMembership.objects.update_or_create(
            project=cloned,
            user=owner,
            defaults={'role': ProjectMembership.ROLE_OWNER},
        )

        categories = _clone_categories(source, cloned)
        groups = _clone_subject_groups(source, cloned)
        resources = _ClonedResources(
            behaviors=_clone_behaviors(source, cloned, categories),
            modifiers=_clone_modifiers(source, cloned),
            subjects=_clone_subjects(source, cloned, groups),
            variables=_clone_variables(source, cloned),
            profiles=_clone_profiles(source, cloned),
            videos=_clone_videos(include_videos, source, cloned),
        )
        _clone_templates(source, cloned, resources)
        if include_sessions:
            _clone_sessions(cloned, source, resources, owner)

        return cloned


def _clone_sessions(cloned, source, resources, owner):
    template_map = {item.name: item for item in cloned.observation_templates.all()}
    session_video_links = []
    annotation_rows = []
    segment_rows = []
    for session in (
        source.sessions.order_by('created_at')
        .select_related('video', 'template', 'keyboard_profile', 'observer')
        .prefetch_related(
            'events__modifiers',
            'events__subjects',
            'annotations',
            'segments',
            'video_links__video',
            'variable_values__definition',
        )
    ):
        new_session = ObservationSession.objects.create(
            project=cloned,
            video=resources.videos.get(session.video_id),
            template=template_map.get(session.template.name) if session.template_id else None,
            keyboard_profile=resources.profiles.get(session.keyboard_profile_id),
            session_kind=session.session_kind,
            workflow_status=session.workflow_status,
            title=session.title,
            description=session.description,
            observer=owner,
            notes=session.notes,
            review_notes=session.review_notes,
            reviewed_by=None,
            reviewed_at=session.reviewed_at,
            locked_at=session.locked_at,
            playback_rate=session.playback_rate,
            frame_step_seconds=session.frame_step_seconds,
            recorded_at=session.recorded_at,
        )
        _clone_session_links(session, new_session, resources, session_video_links)
        _clone_session_events(session, new_session, resources)
        _clone_review_records(session, annotation_rows, new_session, owner, segment_rows)
    if session_video_links:
        SessionVideoLink.objects.bulk_create(session_video_links)
    if annotation_rows:
        SessionAnnotation.objects.bulk_create(annotation_rows)
    if segment_rows:
        ObservationSegment.objects.bulk_create(segment_rows)


def _clone_review_records(session, annotation_rows, new_session, owner, segment_rows):
    for annotation in session.annotations.all():
        annotation_rows.append(
            SessionAnnotation(
                session=new_session,
                timestamp_seconds=annotation.timestamp_seconds,
                title=annotation.title,
                note=annotation.note,
                color=annotation.color,
                created_by=owner,
            )
        )
    for segment in session.segments.all():
        segment_rows.append(
            ObservationSegment(
                session=new_session,
                title=segment.title,
                start_seconds=segment.start_seconds,
                end_seconds=segment.end_seconds,
                status=segment.status,
                assignee=owner if segment.assignee_id else None,
                reviewer=owner if segment.reviewer_id else None,
                notes=segment.notes,
            )
        )


def _clone_session_events(session, new_session, resources):
    for event in session.events.all():
        new_event = ObservationEvent.objects.create(
            session=new_session,
            subject=resources.subjects.get(event.subject_id),
            behavior=resources.behaviors[event.behavior_id],
            event_kind=event.event_kind,
            timestamp_seconds=event.timestamp_seconds,
            frame_index=event.frame_index,
            comment=event.comment,
        )
        new_event.modifiers.set(
            resources.modifiers[item.pk]
            for item in event.modifiers.all()
            if item.pk in resources.modifiers
        )
        new_event.subjects.set(
            resources.subjects[item.pk]
            for item in event.subjects.all()
            if item.pk in resources.subjects
        )


def _clone_session_links(session, new_session, resources, session_video_links):
    for value in session.variable_values.all():
        if value.definition_id in resources.variables:
            ObservationVariableValue.objects.create(
                session=new_session,
                definition=resources.variables[value.definition_id],
                value=value.value,
            )
    for link in session.video_links.all():
        if link.video_id in resources.videos:
            session_video_links.append(
                SessionVideoLink(
                    session=new_session,
                    video=resources.videos[link.video_id],
                    sort_order=link.sort_order,
                )
            )


def _clone_videos(include_videos, source, cloned):
    video_map = {}
    if include_videos:
        for video in source.videos.order_by('title'):
            new_video = VideoAsset.objects.create(
                project=cloned,
                title=video.title,
                file=video.file.name,
                notes=video.notes,
            )
            video_map[video.pk] = new_video
    return video_map


def _clone_profiles(source, cloned):
    profile_map = {}
    for profile in source.keyboard_profiles.order_by('name'):
        profile_map[profile.pk] = KeyboardProfile.objects.create(
            project=cloned,
            name=profile.name,
            description=profile.description,
            is_default=profile.is_default,
            behavior_bindings=profile.behavior_bindings,
            modifier_bindings=profile.modifier_bindings,
            subject_bindings=profile.subject_bindings,
        )
    return profile_map


def _clone_templates(source, cloned, resources):
    for template in source.observation_templates.order_by('name').prefetch_related(
        'behaviors', 'modifiers', 'subjects', 'variable_definitions'
    ):
        new_template = ObservationTemplate.objects.create(
            project=cloned,
            name=template.name,
            description=template.description,
            default_session_kind=template.default_session_kind,
        )
        new_template.behaviors.set(
            [
                resources.behaviors[item.pk]
                for item in template.behaviors.all()
                if item.pk in resources.behaviors
            ]
        )
        new_template.modifiers.set(
            [
                resources.modifiers[item.pk]
                for item in template.modifiers.all()
                if item.pk in resources.modifiers
            ]
        )
        new_template.subjects.set(
            [
                resources.subjects[item.pk]
                for item in template.subjects.all()
                if item.pk in resources.subjects
            ]
        )
        new_template.variable_definitions.set(
            [
                resources.variables[item.pk]
                for item in template.variable_definitions.all()
                if item.pk in resources.variables
            ]
        )


def _clone_behaviors(source, cloned, category_map):
    behavior_map = {}
    for behavior in source.behaviors.order_by('sort_order', 'name').select_related('category'):
        behavior_map[behavior.pk] = Behavior.objects.create(
            project=cloned,
            category=category_map.get(behavior.category_id),
            name=behavior.name,
            description=behavior.description,
            key_binding=behavior.key_binding,
            color=behavior.color,
            mode=behavior.mode,
            sort_order=behavior.sort_order,
        )
    return behavior_map


def _clone_variables(source, cloned):
    variable_map = {}
    for variable in source.variable_definitions.order_by('sort_order', 'label'):
        variable_map[variable.pk] = IndependentVariableDefinition.objects.create(
            project=cloned,
            label=variable.label,
            description=variable.description,
            value_type=variable.value_type,
            set_values=variable.set_values,
            default_value=variable.default_value,
            sort_order=variable.sort_order,
        )
    return variable_map


def _clone_subjects(source, cloned, group_map):
    subject_map = {}
    for subject in source.subjects.order_by('sort_order', 'name').prefetch_related('groups'):
        new_subject = Subject.objects.create(
            project=cloned,
            name=subject.name,
            description=subject.description,
            key_binding=subject.key_binding,
            color=subject.color,
            sort_order=subject.sort_order,
        )
        new_subject.groups.set(
            [group_map[group.pk] for group in subject.groups.all() if group.pk in group_map]
        )
        subject_map[subject.pk] = new_subject
    return subject_map


def _clone_subject_groups(source, cloned):
    group_map = {}
    for group in source.subject_groups.order_by('sort_order', 'name'):
        group_map[group.pk] = SubjectGroup.objects.create(
            project=cloned,
            name=group.name,
            description=group.description,
            color=group.color,
            sort_order=group.sort_order,
        )
    return group_map


def _clone_modifiers(source, cloned):
    modifier_map = {}
    for modifier in source.modifiers.order_by('sort_order', 'name'):
        modifier_map[modifier.pk] = Modifier.objects.create(
            project=cloned,
            name=modifier.name,
            description=modifier.description,
            key_binding=modifier.key_binding,
            sort_order=modifier.sort_order,
        )
    return modifier_map


def _clone_categories(source, cloned):
    category_map = {}
    for category in source.categories.order_by('sort_order', 'name'):
        category_map[category.pk] = BehaviorCategory.objects.create(
            project=cloned,
            name=category.name,
            color=category.color,
            sort_order=category.sort_order,
        )
    return category_map
