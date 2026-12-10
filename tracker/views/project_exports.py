"""Download project statistics and exchange formats."""

from __future__ import annotations

import io
import zipfile

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.utils.text import slugify
from django.views.decorators.http import require_GET
from openpyxl import Workbook

from .access import (
    get_accessible_project,
    get_accessible_session,
)
from .boris_project import (
    _normalize_boris_native_export_profile,
    build_native_boris_project_payload,
    build_project_boris_payload,
)
from .bundles import (
    build_reproducibility_bundle,
)
from .compatibility_reports import (
    build_project_compatibility_report,
)
from .constants import (
    OBSERVED_SPAN_SECONDS_LABEL,
    POINT_COUNT_LABEL,
    SYNCED_VIDEOS_LABEL,
)
from .downloads import json_download
from .ethograms import (
    build_ethogram_payload,
)
from .project_statistics import (
    build_agreement_analysis,
    build_project_statistics,
)
from .spreadsheets import (
    _append_autosized_sheet,
    _autosize_workbook,
)


@login_required
@require_GET
def project_export_xlsx(request, pk: int):  # pragma: no cover
    """Download the project as an Excel workbook."""
    project = get_accessible_project(request.user, pk)
    analytics = build_project_statistics(project)
    workbook = Workbook()
    overview = workbook.active
    overview.title = 'Overview'
    overview.append(['Project', project.name])
    overview.append(['Sessions', analytics['session_count']])
    overview.append(['Videos', analytics['video_count']])
    overview.append(['Behaviors', analytics['behavior_count']])
    overview.append(['Annotations', analytics['annotation_count']])
    overview.append(['Events', analytics['event_count']])
    overview.append([OBSERVED_SPAN_SECONDS_LABEL, analytics['observed_span_seconds']])

    _append_autosized_sheet(
        workbook,
        'Sessions',
        [
            'Session',
            'Observer',
            'Primary video',
            SYNCED_VIDEOS_LABEL,
            'Event count',
            'Annotations',
            POINT_COUNT_LABEL,
            'Open states',
            OBSERVED_SPAN_SECONDS_LABEL,
            'State duration seconds',
        ],
        [
            [
                row['title'],
                row['observer'],
                row['video'],
                row['synced_video_count'],
                row['event_count'],
                row['annotation_count'],
                row['point_event_count'],
                row['open_state_count'],
                row['observed_span_seconds'],
                row['state_duration_seconds'],
            ]
            for row in analytics['session_rows']
        ],
    )
    _append_autosized_sheet(
        workbook,
        'Behaviors',
        [
            'Category',
            'Behavior',
            'Mode',
            'Sessions used',
            POINT_COUNT_LABEL,
            'Start count',
            'Stop count',
            'Segments',
            'Duration seconds',
        ],
        [
            [
                row['category'],
                row['name'],
                row['mode'],
                row['session_count'],
                row['point_count'],
                row['start_count'],
                row['stop_count'],
                row['segment_count'],
                row['duration_seconds'],
            ]
            for row in analytics['behavior_rows']
        ],
    )
    _append_autosized_sheet(
        workbook,
        'Subjects',
        ['Subject', 'Behavior', 'Mode', POINT_COUNT_LABEL, 'Segment count', 'Duration seconds'],
        [
            [
                row['subject'],
                row['behavior'],
                row['mode'],
                row['point_count'],
                row['segment_count'],
                row['duration_seconds'],
            ]
            for row in analytics['subject_rows']
        ],
    )
    _append_autosized_sheet(
        workbook,
        'Transitions',
        ['From behavior', 'To behavior', 'Count'],
        [
            [row['from_behavior'], row['to_behavior'], row['count']]
            for row in analytics['transition_rows']
        ],
    )
    reference_session_id = request.GET.get('reference_session')
    comparison_session_id = request.GET.get('comparison_session')
    if reference_session_id and comparison_session_id:
        reference_session = get_accessible_session(request.user, int(reference_session_id))
        comparison_session = get_accessible_session(request.user, int(comparison_session_id))
        if (
            reference_session.project_id == project.pk
            and comparison_session.project_id == project.pk
        ):
            agreement = build_agreement_analysis(reference_session, comparison_session)
            agreement_sheet = workbook.create_sheet('Agreement')
            agreement_sheet.append(['Reference session', reference_session.title])
            agreement_sheet.append(['Comparison session', comparison_session.title])
            agreement_sheet.append(['Bucket seconds', agreement['bucket_seconds']])
            agreement_sheet.append(['Bucket count', agreement['bucket_count']])
            agreement_sheet.append(['Percent agreement', agreement['percent_agreement']])
            agreement_sheet.append(['Cohen kappa', agreement['cohen_kappa']])
            agreement_sheet.append([])
            agreement_sheet.append(['Reference label', 'Comparison label', 'Count'])
            for row in agreement['confusion_rows']:
                agreement_sheet.append(
                    [row['reference_label'], row['comparison_label'], row['count']]
                )

    _autosize_workbook(workbook)
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = (
        f'attachment; filename="{slugify(project.name) or "project"}_analytics.xlsx"'
    )
    workbook.save(response)
    return response


@login_required
@require_GET
def project_export_bundle(request, pk: int):  # pragma: no cover
    """Download the project as a reproducibility ZIP archive."""
    project = get_accessible_project(request.user, pk)
    bundle_files = build_reproducibility_bundle(project)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in bundle_files.items():
            archive.writestr(name, content)
    response = HttpResponse(buffer.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = (
        f'attachment; filename="{slugify(project.name) or "project"}_bundle.zip"'
    )
    return response


@login_required
@require_GET
def project_export_boris_json(request, pk: int):  # pragma: no cover
    """Download the project as a BORIS-compatible JSON document."""
    project = get_accessible_project(request.user, pk)
    payload = build_project_boris_payload(project)
    filename = f'{slugify(project.name) or "project"}_boris_project.json'
    response = json_download(payload)
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_GET
def project_export_boris_native(request, pk: int, profile: str):  # pragma: no cover
    """Download the project as a native BORIS project for the requested version."""
    project = get_accessible_project(request.user, pk)
    try:
        profile_key = _normalize_boris_native_export_profile(profile)
    except ValueError as exc:
        raise Http404(str(exc)) from exc
    payload = build_native_boris_project_payload(project, profile=profile_key)
    filename = f'{slugify(project.name) or "project"}_boris_{profile_key}.boris'
    response = json_download(payload)
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
@require_GET
def project_export_compatibility_report(request, pk: int):  # pragma: no cover
    """Download the project as a format compatibility report."""
    project = get_accessible_project(request.user, pk)
    report = build_project_compatibility_report(project)
    response = json_download(report)
    response['Content-Disposition'] = (
        f'attachment; filename="project_{project.pk}_compatibility_report.json"'
    )
    return response


@login_required
@require_GET
def project_export_ethogram(request, pk: int):  # pragma: no cover
    """Download the project as a portable ethogram."""
    project = get_accessible_project(request.user, pk)
    payload = build_ethogram_payload(project)
    filename = f'{slugify(project.name) or "project"}_ethogram.json'
    response = json_download(payload)
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
