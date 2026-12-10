"""Restore observations, metadata, events and annotations from exchange files."""

from __future__ import annotations

from django.db import transaction
from django.utils.translation import gettext as _

from tracker.models import (
    ObservationEvent,
    ObservationSegment,
    ObservationSession,
    ObservationVariableValue,
    SessionAnnotation,
)

from .events import (
    resolve_event_kind,
)
from .import_values import (
    _coerce_name_list,
    _coerce_named_items,
    _coerce_object_rows,
    _extract_media_labels,
    _is_supported_observation_schema,
    _is_supported_session_schema,
    _resolve_behavior_name,
    _resolve_event_kind_token,
    _schema_matches,
)
from .timecodes import (
    _append_note_line,
    _decimal,
)


@transaction.atomic
def import_session_payload(
    session: ObservationSession, payload: dict, clear_existing: bool = False
) -> tuple[int, int]:
    """Restore session data and return the imported event and annotation counts."""
    if clear_existing:
        session.events.all().delete()
        session.annotations.all().delete()
        session.segments.all().delete()

    variable_map = {item.label: item for item in session.project.variable_definitions.all()}

    event_items, variable_items, metadata_items, annotation_items, segment_items = (
        _read_session_items(payload, session)
    )

    event_count = _import_session_events(session, event_items)

    _import_session_variables(variable_items, variable_map, session)

    if payload.get('workflow_status') in {
        ObservationSession.STATUS_DRAFT,
        ObservationSession.STATUS_IN_REVIEW,
        ObservationSession.STATUS_VALIDATED,
        ObservationSession.STATUS_LOCKED,
    }:
        session.workflow_status = payload['workflow_status']
        session.review_notes = payload.get('review_notes', session.review_notes or '')
        session.save(update_fields=['workflow_status', 'review_notes'])

    _apply_cowlog_metadata(payload, metadata_items, variable_map, session)

    annotation_count = _import_session_annotations(session, annotation_items)

    _import_session_segments(session, segment_items)

    return event_count, annotation_count


def _import_session_segments(session, segment_items):
    member_lookup = {
        membership.user.username: membership.user
        for membership in session.project.memberships.select_related('user')
    }
    if session.project.owner_id:
        member_lookup.setdefault(session.project.owner.username, session.project.owner)
    for raw_item in segment_items:
        item = dict(raw_item) if isinstance(raw_item, dict) else {}
        status = (
            item.get('status') or ObservationSegment.STATUS_TODO
        ).strip() or ObservationSegment.STATUS_TODO
        if status not in {choice[0] for choice in ObservationSegment.STATUS_CHOICES}:
            status = ObservationSegment.STATUS_TODO
        ObservationSegment.objects.create(
            session=session,
            title=(item.get('title') or _('Imported segment')).strip()[:160]
            or _('Imported segment'),
            start_seconds=_decimal(item.get('start_seconds', item.get('start', 0)), default='0'),
            end_seconds=_decimal(
                item.get('end_seconds', item.get('end', item.get('start_seconds', 0))), default='0'
            ),
            status=status,
            assignee=member_lookup.get((item.get('assignee') or '').strip()),
            reviewer=member_lookup.get((item.get('reviewer') or '').strip()),
            notes=(item.get('notes') or item.get('note') or '').strip(),
        )


def _import_session_annotations(session, annotation_items):
    for raw_item in annotation_items:
        item = dict(raw_item) if isinstance(raw_item, dict) else {}
        SessionAnnotation.objects.create(
            session=session,
            timestamp_seconds=_decimal(
                item.get('timestamp_seconds', item.get('time', item.get('timestamp'))),
                default='0',
                frame_rate=item.get('fps') or item.get('frame_rate') or item.get('framerate'),
            ),
            title=(item.get('title') or 'Note').strip()[:120] or 'Note',
            note=(item.get('note') or item.get('comment') or item.get('text') or '').strip(),
            color=item.get('color', '#f59e0b'),
            created_by=session.observer,
        )
    return len(annotation_items)


def _apply_cowlog_metadata(payload, metadata_items, variable_map, session):
    if _schema_matches(payload.get('schema'), r'cowlog-results-v\d+') and metadata_items:
        metadata_notes = []
        for key in ('session', 'project', 'primary_video', 'observer'):
            value = str(metadata_items.get(key, '')).strip()
            if value:
                metadata_notes.append(f'{key}: {value}')
        fps_metadata = None
        for key in ('fps', 'frame_rate', 'framerate'):
            value = str(metadata_items.get(key, '')).strip()
            if value:
                fps_metadata = value
                break
        if fps_metadata:
            fps_definition = next(
                (
                    definition
                    for label, definition in variable_map.items()
                    if label.casefold().replace(' ', '_') in {'fps', 'frame_rate', 'framerate'}
                ),
                None,
            )
            if fps_definition is not None:
                ObservationVariableValue.objects.update_or_create(
                    session=session,
                    definition=fps_definition,
                    defaults={'value': fps_metadata},
                )
        if metadata_notes:
            session.notes = _append_note_line(
                session.notes,
                str(
                    _('Imported CowLog metadata: %(items)s') % {'items': '; '.join(metadata_notes)}
                ),
            )
            session.save(update_fields=['notes'])


def _import_session_variables(variable_items, variable_map, session):
    if not isinstance(variable_items, dict):
        variable_items = {
            item.get('label') or item.get('name'): item.get('value')
            for item in _coerce_named_items(variable_items, label_mode=True)
        }
    for label, value in variable_items.items():
        definition = variable_map.get(label)
        if definition is None:
            continue
        ObservationVariableValue.objects.update_or_create(
            session=session,
            definition=definition,
            defaults={'value': str(value)},
        )


def _import_session_events(session, event_items):
    modifier_map = {item.name: item for item in session.project.modifiers.all()}
    behavior_map = {item.name: item for item in session.project.behaviors.all()}
    subject_map = {item.name: item for item in session.project.subjects.all()}
    event_count = 0
    for raw_item in event_items:
        item = dict(raw_item) if isinstance(raw_item, dict) else {}
        behavior_name = _resolve_behavior_name(item)
        behavior = behavior_map.get(behavior_name)
        if behavior is None:
            continue
        explicit_kind = _resolve_event_kind_token(item.get('event_kind') or item.get('type'))
        event = ObservationEvent.objects.create(
            session=session,
            behavior=behavior,
            event_kind=resolve_event_kind(session, behavior, explicit_kind),
            timestamp_seconds=_decimal(
                item.get('timestamp_seconds', item.get('time', item.get('timestamp'))),
                default='0',
                frame_rate=item.get('fps') or item.get('frame_rate') or item.get('framerate'),
            ),
            frame_index=item.get('frame_index') or item.get('frame') or None,
            comment=str(
                item.get('comment')
                or item.get('note')
                or item.get('remarks')
                or item.get('image_path')
                or item.get('frame_file')
                or ''
            ).strip(),
        )
        subject_names = _coerce_name_list(item.get('subjects'))
        if item.get('subject') and item.get('subject') not in subject_names:
            subject_names = [item.get('subject'), *subject_names]
        subjects = [subject_map[name] for name in subject_names if name in subject_map]
        if subjects:
            event.subject = subjects[0]
            event.save(update_fields=['subject'])
            event.subjects.set(subjects)
        modifier_names = _coerce_name_list(item.get('modifiers') or item.get('modifier'))
        modifiers = [modifier_map[name] for name in modifier_names if name in modifier_map]
        if modifiers:
            event.modifiers.set(modifiers)
        event_count += 1
    return event_count


def _read_session_items(payload, session):
    event_items: list[dict] = []
    annotation_items: list[dict] = []
    segment_items: list[dict] = []
    variable_items = payload.get('variables', {}) or payload.get('independent_variables', {}) or {}
    metadata_items = payload.get('metadata') if isinstance(payload.get('metadata'), dict) else {}

    if _is_supported_session_schema(payload.get('schema')) or payload.get('schema') in {
        'pybehaviorlog-v6-session'
    }:
        event_items = _coerce_object_rows(payload.get('events'))
        annotation_items = _coerce_object_rows(payload.get('annotations'))
        segment_items = _coerce_object_rows(payload.get('segments'))
    elif (
        _is_supported_observation_schema(payload.get('schema'))
        or payload.get('observations')
        or payload.get('events')
    ):
        observations = payload.get('observations', [])
        if isinstance(observations, dict):
            observations = list(observations.values())
        if observations:
            merged_variables: dict = {}
            multi_observation = len(observations) > 1
            imported_observation_labels: list[str] = []
            imported_media_labels: list[str] = []
            for observation in observations:
                if not isinstance(observation, dict):
                    continue
                observation_label = (
                    observation.get('title')
                    or observation.get('description')
                    or observation.get('id')
                    or observation.get('observation_id')
                    or ''
                )
                if observation_label:
                    imported_observation_labels.append(str(observation_label))
                imported_media_labels.extend(_extract_media_labels(observation))
                observation_events = _read_observation_events(
                    observation, multi_observation, observation_label
                )
                observation_annotations = _read_observation_annotations(
                    observation, multi_observation, observation_label
                )
                event_items.extend(observation_events)
                annotation_items.extend(observation_annotations)
                segment_items.extend(_coerce_object_rows(observation.get('segments')))
                if isinstance(observation.get('variables'), dict):
                    merged_variables.update(observation.get('variables'))
                if isinstance(observation.get('independent_variables'), dict):
                    merged_variables.update(observation.get('independent_variables'))
            if merged_variables:
                variable_items = merged_variables
            _save_imported_observation_notes(
                imported_observation_labels, session, imported_media_labels
            )
        else:
            event_items = _coerce_object_rows(payload.get('events'))
            annotation_items = _coerce_object_rows(payload.get('annotations'))
            segment_items = _coerce_object_rows(payload.get('segments'))
    else:
        raise ValueError(_('Unsupported session payload format.'))
    return event_items, variable_items, metadata_items, annotation_items, segment_items


def _save_imported_observation_notes(imported_observation_labels, session, imported_media_labels):
    if imported_observation_labels:
        unique_labels = ', '.join(dict.fromkeys(imported_observation_labels))
        session.notes = _append_note_line(
            session.notes,
            str(_('Imported BORIS observations: %(labels)s') % {'labels': unique_labels}),
        )
    if imported_media_labels:
        unique_media = ', '.join(dict.fromkeys(imported_media_labels))
        session.notes = _append_note_line(
            session.notes,
            str(_('Imported BORIS media labels: %(labels)s') % {'labels': unique_media}),
        )
    if imported_observation_labels or imported_media_labels:
        session.save(update_fields=['notes'])


def _read_observation_annotations(observation, multi_observation, observation_label):
    observation_annotations = []
    observation_annotation_rows = _coerce_object_rows(observation.get('annotations'))
    for raw_annotation in observation_annotation_rows:
        annotation_item = (
            dict(raw_annotation) if isinstance(raw_annotation, dict) else raw_annotation
        )
        if multi_observation and isinstance(annotation_item, dict) and observation_label:
            annotation_item['title'] = (
                f'[{observation_label}] {annotation_item.get("title") or "Note"}'
            )[:120]
        observation_annotations.append(annotation_item)
    return observation_annotations


def _read_observation_events(observation, multi_observation, observation_label):
    observation_events = []
    observation_event_rows = _coerce_object_rows(observation.get('events'))
    for raw_event in observation_event_rows:
        event_item = dict(raw_event) if isinstance(raw_event, dict) else raw_event
        if multi_observation and isinstance(event_item, dict) and observation_label:
            existing_comment = (
                event_item.get('comment')
                or event_item.get('note')
                or event_item.get('remarks')
                or ''
            )
            event_item['comment'] = (
                f'[BORIS observation: {observation_label}] {existing_comment}'.strip()
            )
        observation_events.append(event_item)
    return observation_events
