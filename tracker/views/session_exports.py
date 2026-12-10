"""Download session reports and observation exchange files."""

from __future__ import annotations

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from tracker.models import ObservationEvent, ObservationVariableValue

from .access import (
    get_accessible_session,
)
from .boris_project import (
    _normalize_boris_native_export_profile,
    build_native_boris_project_payload,
)
from .boris_tables import (
    build_boris_aggregated_event_rows,
    build_boris_tabular_event_rows,
    build_feral_payload,
)
from .compatibility_reports import (
    build_session_compatibility_report,
)
from .constants import (
    BORIS_LATEST_COMPATIBLE_VERSION,
    TEXT_CONTENT_TYPE,
)
from .downloads import json_download, write_delimited
from .events import (
    serialize_annotation,
    serialize_event,
    serialize_segment,
)
from .import_values import (
    EXTENSION_PROFILE,
)
from .intervals import (
    _format_seconds_token,
    build_behavioral_sequences_text,
    build_binary_table_rows,
    build_textgrid_text,
)
from .media import (
    _relative_media_path,
    build_media_analysis,
)
from .media_fields import (
    _session_frame_rate_value,
    _session_media_duration_value,
)
from .session_data import (
    build_boris_like_payload,
)
from .spreadsheets import (
    _event_rows,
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
)


@login_required
@require_GET
def session_media_analysis_json(request, pk: int):
    """Return lightweight media diagnostics for the player UI."""
    session = get_accessible_session(request.user, pk)
    return JsonResponse({'media_analysis': build_media_analysis(session)})


@login_required
@require_GET
def session_export_html(request, pk: int):  # pragma: no cover
    """Export the event table as a simple standalone HTML report."""
    session = get_accessible_session(request.user, pk)
    response = render(
        request, 'tracker/session_export.html', {'session': session, 'rows': _event_rows(session)}
    )
    response['Content-Disposition'] = f'attachment; filename="session_{session.pk}_events.html"'
    return response


@login_required
@require_GET
def session_export_sql(request, pk: int):  # pragma: no cover
    """Export session events as SQL INSERT statements for downstream analysis."""
    session = get_accessible_session(request.user, pk)
    lines = [
        '-- PyBehaviorLog 0.9.5 SQL export',
        'BEGIN;',
        'CREATE TABLE IF NOT EXISTS pybehaviorlog_event_export (project text, session text, primary_video text, synced_videos text, observer text, category text, behavior text, behavior_mode text, event_kind text, timestamp_seconds numeric(10,3), subjects text, modifiers text, comment text, created_at text);',
    ]
    for row in _event_rows(session):
        escaped = [str(value).replace("'", "''") for value in row]
        lines.append(
            # This exports SQL text for downstream tools; the app never executes it.
            'INSERT INTO pybehaviorlog_event_export (project, session, primary_video, synced_videos, observer, category, behavior, behavior_mode, event_kind, timestamp_seconds, subjects, modifiers, comment, created_at) VALUES ('  # nosec B608
            + f"'{escaped[0]}', '{escaped[1]}', '{escaped[2]}', '{escaped[3]}', '{escaped[4]}', '{escaped[5]}', '{escaped[6]}', '{escaped[7]}', '{escaped[8]}', {escaped[9]}, '{escaped[10]}', '{escaped[11]}', '{escaped[12]}', '{escaped[13]}');"
        )
    lines.append('COMMIT;')
    response = HttpResponse('\n'.join(lines) + '\n', content_type='application/sql; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="session_{session.pk}_events.sql"'
    return response


@login_required
@require_GET
def session_export_compatibility_report(request, pk: int):  # pragma: no cover
    """Download the session as a format compatibility report."""
    session = get_accessible_session(request.user, pk)
    report = build_session_compatibility_report(session)
    response = json_download(report)
    response['Content-Disposition'] = (
        f'attachment; filename="session_{session.pk}_compatibility_report.json"'
    )
    return response


@login_required
@require_GET
def session_export_cowlog_txt(request, pk: int):  # pragma: no cover
    """Download the session as a CowLog results file."""
    session = get_accessible_session(request.user, pk)
    response = HttpResponse(content_type=TEXT_CONTENT_TYPE)
    response['Content-Disposition'] = (
        f'attachment; filename="session_{session.pk}_cowlog_compatible.txt"'
    )
    response.write('# PyBehaviorLog 0.9.5 CowLog-compatible export\n')
    response.write(f'# extension_profile\t{EXTENSION_PROFILE["profile_version"]}\n')
    response.write(f'# session\t{session.title}\n')
    response.write(f'# project\t{session.project.name}\n')
    response.write(f'# observer\t{session.observer.username if session.observer else ""}\n')
    response.write(f'# primary_video\t{session.primary_label}\n')
    fps_value = (
        ObservationVariableValue.objects.filter(
            session=session,
            definition__label__iregex=r'^(fps|frame[_ ]?rate|framerate)$',
        )
        .order_by('definition__sort_order', 'definition__label')
        .values_list('value', flat=True)
        .first()
    )
    if fps_value:
        response.write(f'# fps\t{fps_value}\n')
    report = build_session_compatibility_report(session)
    for warning in report['cowlog']['warnings']:
        response.write(f'# warning\t{warning}\n')
    for annotation in session.annotations.all().order_by('timestamp_seconds', 'pk'):
        response.write(
            '# annotation\t'
            + '\t'.join(
                [
                    _format_seconds_token(annotation.timestamp_seconds),
                    (annotation.title or 'Note').replace('\t', ' '),
                    (annotation.note or '').replace('\t', ' ').replace('\n', ' '),
                ]
            )
            + '\n'
        )
    for event in session.events.all().order_by('timestamp_seconds', 'pk'):
        row = [
            _format_seconds_token(event.timestamp_seconds),
            event.behavior.name,
        ]
        modifiers = [modifier.name for modifier in event.modifiers.order_by('sort_order', 'name')]
        subjects = [subject.name for subject in event.all_subjects_ordered]
        if modifiers:
            row.extend(modifiers)
        if event.behavior.category_id:
            row.append(event.behavior.category.name)
        if event.event_kind != ObservationEvent.KIND_POINT:
            row.append(event.event_kind)
        if subjects:
            row.extend(subjects)
        response.write('\t'.join(row) + '\n')
    return response


@login_required
@require_GET
def session_export_behavioral_sequences(request, pk: int):  # pragma: no cover
    """Download the session as a behavioral sequence listing."""
    session = get_accessible_session(request.user, pk)
    response = HttpResponse(content_type=TEXT_CONTENT_TYPE)
    response['Content-Disposition'] = (
        f'attachment; filename="session_{session.pk}_behavioral_sequences.txt"'
    )
    response.write(build_behavioral_sequences_text(session))
    return response


@login_required
@require_GET
def session_export_textgrid(request, pk: int):  # pragma: no cover
    """Download the session as a Praat TextGrid."""
    session = get_accessible_session(request.user, pk)
    response = HttpResponse(content_type=TEXT_CONTENT_TYPE)
    response['Content-Disposition'] = f'attachment; filename="session_{session.pk}.TextGrid"'
    response.write(build_textgrid_text(session))
    return response


@login_required
@require_GET
def session_export_binary_table_tsv(request, pk: int):  # pragma: no cover
    """Download the session as a tab-separated binary sampling table."""
    session = get_accessible_session(request.user, pk)
    try:
        step_seconds = forms.FloatField().clean(request.GET.get('step', '1'))
    except ValidationError:
        step_seconds = 1.0
    rows = build_binary_table_rows(session, step_seconds=step_seconds)
    response = HttpResponse(content_type='text/tab-separated-values; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="session_{session.pk}_binary_table.tsv"'
    )
    write_delimited(
        response,
        [
            'time',
            *session.project.behaviors.order_by('sort_order', 'name').values_list(
                'name', flat=True
            ),
        ],
        rows,
        delimiter='\t',
    )
    return response


@login_required
@require_GET
def session_export_boris_aggregated_tsv(request, pk: int):  # pragma: no cover
    """Download the session as a BORIS aggregated event table."""
    session = get_accessible_session(request.user, pk)
    headers, rows = build_boris_aggregated_event_rows(session)
    response = HttpResponse(content_type='text/tab-separated-values; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="session_{session.pk}_boris_aggregated_events.tsv"'
    )
    write_delimited(response, headers, rows, delimiter='\t')
    return response


@login_required
@require_GET
def session_export_boris_tabular_tsv(request, pk: int):  # pragma: no cover
    """Download the session as a BORIS tabular event file."""
    session = get_accessible_session(request.user, pk)
    headers, rows = build_boris_tabular_event_rows(session)
    response = HttpResponse(content_type='text/tab-separated-values; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="session_{session.pk}_boris_tabular_events.tsv"'
    )
    write_delimited(response, headers, rows, delimiter='\t')
    return response


@login_required
@require_GET
def session_export_feral_json(request, pk: int):  # pragma: no cover
    """Download the session as a FERAL session document."""
    session = get_accessible_session(request.user, pk)
    payload = build_feral_payload(session)
    response = json_download(payload)
    response['Content-Disposition'] = f'attachment; filename="session_{session.pk}_feral.json"'
    return response


@login_required
@require_GET
def session_export_csv(request, pk: int):  # pragma: no cover
    """Download the session as a semicolon-delimited event table."""
    session = get_accessible_session(request.user, pk)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="session_{session.pk}_events.csv"'
    response.write('﻿')
    write_delimited(
        response,
        [
            'project',
            'session',
            'primary_video',
            'synced_videos',
            'observer',
            'category',
            'behavior',
            'behavior_mode',
            'event_kind',
            'timestamp_seconds',
            'subjects',
            'modifiers',
            'comment',
            'created_at',
        ],
        _event_rows(session),
        delimiter=';',
    )
    return response


@login_required
@require_GET
def session_export_tsv(request, pk: int):  # pragma: no cover
    """Download the session as a tab-separated event table."""
    session = get_accessible_session(request.user, pk)
    response = HttpResponse(content_type='text/tab-separated-values; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="session_{session.pk}_events.tsv"'
    write_delimited(
        response,
        ['time', 'behavior', 'event_kind', 'subjects', 'modifiers', 'comment'],
        (
            [
                str(event.timestamp_seconds),
                event.behavior.name,
                event.event_kind,
                event.subjects_display,
                event.modifiers_display,
                event.comment,
            ]
            for event in session.events.all()
        ),
        delimiter='\t',
    )
    return response


@login_required
@require_GET
def session_export_json(request, pk: int):
    """Download the session as a PyBehaviorLog observation document."""
    session = get_accessible_session(request.user, pk)
    payload = {
        'schema': 'pybehaviorlog-0.9.5-session',
        'boris_compatibility_target': BORIS_LATEST_COMPATIBLE_VERSION,
        'project': session.project.name,
        'session': session.title,
        'video': session.primary_label,
        'media_duration_seconds': _session_media_duration_value(session),
        'fps': _session_frame_rate_value(session),
        'primary_media_path': _relative_media_path(
            session.all_videos_ordered[0] if session.all_videos_ordered else None
        ),
        'synced_videos': [video.title for video in session.all_videos_ordered],
        'media_paths': [
            _relative_media_path(video)
            for video in session.all_videos_ordered
            if _relative_media_path(video)
        ],
        'observer': session.observer.username if session.observer else None,
        'statistics': build_statistics(session),
        'integrity_report': build_integrity_report(session),
        'interval_rows': build_interval_rows(session),
        'timeline_buckets': build_timeline_buckets(session),
        'track_rows': build_track_rows(session),
        'subject_rows': build_subject_statistics(session),
        'transition_rows': build_transition_rows(session),
        'audit_rows': build_audit_rows(session),
        'workflow_status': session.workflow_status,
        'review_notes': session.review_notes,
        'variables': {item.definition.label: item.value for item in session.variable_values.all()},
        'events': [serialize_event(event) for event in session.events.all()],
        'annotations': [serialize_annotation(item) for item in session.annotations.all()],
        'segments': [
            serialize_segment(item)
            for item in session.segments.select_related('assignee', 'reviewer').all()
        ],
    }
    response = json_download(payload)
    response['Content-Disposition'] = f'attachment; filename="session_{session.pk}_events.json"'
    return response


@login_required
@require_GET
def session_export_boris_json(request, pk: int):  # pragma: no cover
    """Download the session as a BORIS-compatible JSON document."""
    session = get_accessible_session(request.user, pk)
    payload = build_boris_like_payload(session)
    response = json_download(payload)
    response['Content-Disposition'] = f'attachment; filename="session_{session.pk}_boris_like.json"'
    return response


@login_required
@require_GET
def session_export_boris_native(request, pk: int, profile: str):  # pragma: no cover
    """Download the session as a native BORIS project for the requested version."""
    session = get_accessible_session(request.user, pk)
    try:
        profile_key = _normalize_boris_native_export_profile(profile)
    except ValueError as exc:
        raise Http404(str(exc)) from exc
    payload = build_native_boris_project_payload(
        session.project, profile=profile_key, sessions=[session]
    )
    response = json_download(payload)
    response['Content-Disposition'] = (
        f'attachment; filename="session_{session.pk}_boris_{profile_key}.boris"'
    )
    return response
