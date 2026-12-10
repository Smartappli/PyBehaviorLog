"""Read project bundles and import projects with their coding resources."""

from __future__ import annotations

import io
import json
import zipfile

from django.db import transaction
from django.utils.translation import gettext as _

from tracker.models import (
    IndependentVariableDefinition,
    ObservationAuditLog,
    ObservationSession,
    ObservationTemplate,
    Project,
    Subject,
    SubjectGroup,
)

from .constants import (
    BORIS_PROJECT_JSON,
    JSON_EXTENSION,
)
from .ethograms import (
    import_ethogram_payload,
)
from .import_values import (
    _coerce_name_list,
    _coerce_named_items,
    _extract_media_import_entries,
    _extract_media_labels,
    _extract_observation_entries,
    _is_supported_project_schema,
)
from .media import (
    _get_or_create_imported_video,
)
from .native_import import (
    _is_native_boris_project_payload,
    normalize_native_boris_project_payload,
)
from .session_data import (
    _sync_session_videos,
)
from .session_import import (
    import_session_payload,
)


def load_project_import_payload(uploaded_file) -> tuple[dict, dict[str, dict]]:
    """Load a JSON project payload from either a JSON file or a ZIP bundle."""
    raw_bytes = uploaded_file.read()
    buffer = io.BytesIO(raw_bytes)
    bundled_sessions: dict[str, dict] = {}
    if zipfile.is_zipfile(buffer):
        with zipfile.ZipFile(buffer) as archive:
            names = archive.namelist()
            candidate = BORIS_PROJECT_JSON if BORIS_PROJECT_JSON in names else None
            if candidate is None:
                candidate = next(
                    (
                        name
                        for name in names
                        if name.endswith(JSON_EXTENSION) and ('project' in name or 'bundle' in name)
                    ),
                    None,
                )
            if candidate is None:
                raise ValueError(_('The uploaded archive does not contain a project JSON file.'))
            payload = json.loads(archive.read(candidate).decode('utf-8'))
            for name in names:
                if name.startswith('sessions/') and name.endswith(JSON_EXTENSION):
                    bundled_sessions[name] = json.loads(archive.read(name).decode('utf-8'))
            return payload, bundled_sessions
    try:
        return json.loads(raw_bytes.decode('utf-8')), bundled_sessions
    except UnicodeDecodeError as exc:
        raise ValueError(_('The uploaded file is not valid UTF-8 JSON.')) from exc


@transaction.atomic
def import_project_payload(
    project: Project,
    payload: dict,
    actor,
    import_sessions: bool = True,
    create_live_sessions: bool = True,
    bundled_sessions: dict[str, dict] | None = None,
) -> dict[str, int]:
    """Import a richer BORIS-like project payload into an existing project."""
    bundled_sessions = bundled_sessions or {}
    if _is_native_boris_project_payload(payload):
        payload = normalize_native_boris_project_payload(payload)
    schema = payload.get('schema')
    if not _is_supported_project_schema(schema):
        raise ValueError(_('Unsupported project payload format.'))

    ethogram_payload = payload.get('ethogram') or payload
    categories_created, modifiers_created, behaviors_created = import_ethogram_payload(
        project,
        {
            **ethogram_payload,
            'schema': ethogram_payload.get('schema', 'pybehaviorlog-0.9.5-ethogram'),
        },
        replace_existing=False,
    )

    subject_group_count, subject_count = _import_project_subjects(project, payload)
    variable_count = _import_project_variables(payload, project)
    template_count = _import_project_templates(payload, project)
    counts = (
        _import_project_observations(
            payload, bundled_sessions, project, create_live_sessions, actor
        )
        if import_sessions
        else (0, 0, 0)
    )
    return {
        'categories_created': categories_created,
        'modifiers_created': modifiers_created,
        'behaviors_created': behaviors_created,
        'subject_groups_created': subject_group_count,
        'subjects_created': subject_count,
        'variables_created': variable_count,
        'templates_created': template_count,
        'sessions_imported': counts[0],
        'events_imported': counts[1],
        'annotations_imported': counts[2],
    }


def _import_project_observations(payload, bundled_sessions, project, create_live_sessions, actor):
    session_count = imported_event_count = imported_annotation_count = 0
    session_entries = _extract_observation_entries(payload)
    if not session_entries and bundled_sessions:
        session_entries = list(bundled_sessions.values())
    for index, session_payload in enumerate(session_entries, start=1):
        observation = (session_payload.get('observations') or [{}])[0]
        title = (
            observation.get('title')
            or observation.get('description')
            or session_payload.get('session')
            or session_payload.get('title')
            or _('Imported session %(index)s') % {'index': index}
        )
        synced_titles = _extract_media_labels(observation) or _extract_media_labels(session_payload)
        media_entries = _extract_media_import_entries(observation) or _extract_media_import_entries(
            session_payload
        )
        primary_label = synced_titles[0] if synced_titles else ''
        if not primary_label and media_entries:
            primary_label = media_entries[0]['title']
        existing_video = (
            project.videos.filter(title=primary_label).first() if primary_label else None
        )
        if existing_video is None and media_entries:
            primary_entry = media_entries[0]
            existing_video = _get_or_create_imported_video(
                project,
                title=primary_entry['title'],
                media_path=primary_entry['path'],
            )
        if existing_video is None and not create_live_sessions and primary_label:
            continue
        session_kind = (
            ObservationSession.KIND_MEDIA if existing_video else ObservationSession.KIND_LIVE
        )
        notes_parts = _project_observation_notes(
            observation, session_payload, synced_titles, media_entries
        )
        session, _created = ObservationSession.objects.update_or_create(
            project=project,
            title=title,
            defaults={
                'observer': actor,
                'video': existing_video,
                'session_kind': session_kind,
                'description': session_payload.get('description', ''),
                'notes': '\n'.join(notes_parts).strip(),
                'review_notes': session_payload.get('review_notes', ''),
                'workflow_status': session_payload.get(
                    'workflow_status', ObservationSession.STATUS_DRAFT
                ),
            },
        )
        _link_imported_media(media_entries, project, synced_titles, session)
        event_count, annotation_count = import_session_payload(
            session, session_payload, clear_existing=True
        )
        ObservationAuditLog.objects.create(
            session=session,
            actor=actor,
            action=ObservationAuditLog.ACTION_IMPORT,
            target_type=ObservationAuditLog.TARGET_IMPORT,
            target_id=session.id,
            summary=f'Imported project session {session.title}.',
            payload={
                'source_schema': payload.get('schema'),
                'event_count': event_count,
                'annotation_count': annotation_count,
            },
        )
        session_count += 1
        imported_event_count += event_count
        imported_annotation_count += annotation_count
    return session_count, imported_event_count, imported_annotation_count


def _link_imported_media(media_entries, project, synced_titles, session):
    for media_entry in media_entries:
        _get_or_create_imported_video(
            project,
            title=media_entry['title'],
            media_path=media_entry['path'],
        )
    matched_titles = synced_titles + [entry['title'] for entry in media_entries]
    matched_videos = list(project.videos.filter(title__in=matched_titles))
    if matched_videos:
        _sync_session_videos(session, matched_videos)


def _project_observation_notes(observation, session_payload, synced_titles, media_entries):
    notes_parts = [
        item
        for item in [
            observation.get('note'),
            session_payload.get('review_notes'),
        ]
        if item
    ]
    if synced_titles:
        notes_parts.append(
            _('Imported media titles: %(titles)s')
            % {'titles': ', '.join(dict.fromkeys(synced_titles))}
        )
    if media_entries:
        notes_parts.append(
            _('Imported BORIS media paths: %(paths)s')
            % {
                'paths': ', '.join(
                    dict.fromkeys(entry['path'] for entry in media_entries if entry['path'])
                )
            }
        )
    return notes_parts


def _import_project_templates(payload, project):
    template_count = 0
    subject_map = {subject.name: subject for subject in project.subjects.all()}
    variable_map = {item.label: item for item in project.variable_definitions.all()}
    behavior_map = {item.name: item for item in project.behaviors.all()}
    modifier_map = {item.name: item for item in project.modifiers.all()}
    for item in _coerce_named_items(
        payload.get('observation_templates') or payload.get('templates')
    ):
        template, created = ObservationTemplate.objects.update_or_create(
            project=project,
            name=item['name'],
            defaults={
                'description': item.get('description', ''),
                'default_session_kind': item.get(
                    'default_session_kind', ObservationSession.KIND_MEDIA
                ),
            },
        )
        template.behaviors.set(
            [
                behavior_map[name]
                for name in _coerce_name_list(item.get('behaviors') or item.get('codes'))
                if name in behavior_map
            ]
        )
        template.modifiers.set(
            [
                modifier_map[name]
                for name in _coerce_name_list(item.get('modifiers'))
                if name in modifier_map
            ]
        )
        template.subjects.set(
            [
                subject_map[name]
                for name in _coerce_name_list(item.get('subjects'))
                if name in subject_map
            ]
        )
        template.variable_definitions.set(
            [
                variable_map[name]
                for name in _coerce_name_list(
                    item.get('variable_definitions') or item.get('variables')
                )
                if name in variable_map
            ]
        )
        template_count += int(created)
    return template_count


def _import_project_variables(payload, project):
    variable_count = 0
    for item in _coerce_named_items(
        payload.get('variables') or payload.get('independent_variables'), label_mode=True
    ):
        _definition, created = IndependentVariableDefinition.objects.update_or_create(
            project=project,
            label=item.get('label') or item.get('name') or item.get('code'),
            defaults={
                'description': item.get('description', ''),
                'value_type': item.get('value_type', IndependentVariableDefinition.TYPE_TEXT),
                'set_values': (
                    ', '.join(item.get('set_values', []))
                    if isinstance(item.get('set_values'), list)
                    else item.get('set_values', '')
                ),
                'default_value': str(item.get('default_value', '')),
                'sort_order': int(item.get('sort_order', 0)),
            },
        )
        variable_count += int(created)
    return variable_count


def _import_project_subjects(project, payload):
    subject_group_map = {group.name: group for group in project.subject_groups.all()}
    subject_group_count = subject_count = 0
    for item in _coerce_named_items(payload.get('subject_groups') or payload.get('groups')):
        group, created = SubjectGroup.objects.update_or_create(
            project=project,
            name=item.get('name') or item.get('code'),
            defaults={
                'description': item.get('description', ''),
                'color': item.get('color', '#7c3aed'),
                'sort_order': int(item.get('sort_order', 0)),
            },
        )
        subject_group_map[group.name] = group
        subject_group_count += int(created)

    for item in _coerce_named_items(payload.get('subjects')):
        subject, created = Subject.objects.update_or_create(
            project=project,
            name=item.get('name') or item.get('code'),
            defaults={
                'description': item.get('description', ''),
                'key_binding': (item.get('key_binding') or '')[:1],
                'color': item.get('color', '#9333ea'),
                'sort_order': int(item.get('sort_order', 0)),
            },
        )
        subject.groups.set(
            [
                subject_group_map[name]
                for name in item.get('groups', [])
                if name in subject_group_map
            ]
        )
        subject_count += int(created)
    return subject_group_count, subject_count
