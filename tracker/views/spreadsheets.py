"""Build workbooks and event tables for export."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.views.decorators.http import require_GET
from openpyxl import Workbook

from tracker.models import ObservationSession

from .access import (
    get_accessible_session,
)
from .constants import (
    OBSERVED_SPAN_SECONDS_LABEL,
    POINT_COUNT_LABEL,
    SYNCED_VIDEOS_LABEL,
)
from .statistics import (
    build_integrity_report,
    build_interval_rows,
    build_statistics,
    build_timeline_buckets,
)


def _event_rows(session: ObservationSession):  # pragma: no cover
    linked_titles = ', '.join(video.title for video in session.all_videos_ordered)
    for event in session.events.all():
        yield [
            session.project.name,
            session.title,
            session.primary_label,
            linked_titles,
            session.observer.username if session.observer else '',
            event.behavior.category.name if event.behavior.category else '',
            event.behavior.name,
            event.behavior.mode,
            event.event_kind,
            str(event.timestamp_seconds),
            event.subjects_display,
            event.modifiers_display,
            event.comment,
            event.created_at.isoformat(),
        ]


def _annotation_rows(session: ObservationSession):  # pragma: no cover
    for annotation in session.annotations.all():
        yield [
            session.project.name,
            session.title,
            str(annotation.timestamp_seconds),
            annotation.title,
            annotation.note,
            annotation.color,
            annotation.created_by.username if annotation.created_by else '',
            annotation.created_at.isoformat(),
        ]


def _append_autosized_sheet(
    workbook: Workbook, title: str, headers: list[str], rows: list[list]
):  # pragma: no cover
    sheet = workbook.create_sheet(title)
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    return sheet


def _autosize_workbook(workbook: Workbook):  # pragma: no cover
    for sheet in workbook.worksheets:
        for column_cells in sheet.columns:
            max_len = 0
            column_letter = column_cells[0].column_letter
            for cell in column_cells:
                if cell.data_type in {'f', 'e'}:
                    cell.data_type = 's'  # Observation text is always literal in an export.
                value = '' if cell.value is None else str(cell.value)
                max_len = max(max_len, len(value))
            sheet.column_dimensions[column_letter].width = min(max_len + 2, 48)


@login_required
@require_GET
def session_export_xlsx(request, pk: int):  # pragma: no cover
    """Download the session as an Excel workbook."""
    session = get_accessible_session(request.user, pk)
    workbook = Workbook()
    events_sheet = workbook.active
    events_sheet.title = 'Events'
    events_sheet.append(
        [
            'Project',
            'Session',
            'Primary video',
            SYNCED_VIDEOS_LABEL,
            'Observer',
            'Category',
            'Behavior',
            'Behavior mode',
            'Event kind',
            'Timestamp seconds',
            'Modifiers',
            'Comment',
            'Created at',
        ]
    )
    for row in _event_rows(session):
        events_sheet.append(row)

    annotations_sheet = workbook.create_sheet('Annotations')
    annotations_sheet.append(
        [
            'Project',
            'Session',
            'Timestamp seconds',
            'Title',
            'Note',
            'Color',
            'Created by',
            'Created at',
        ]
    )
    for row in _annotation_rows(session):
        annotations_sheet.append(row)

    _add_session_statistics_sheet(session, workbook)

    _add_interval_sheet(workbook, session)

    integrity_sheet = workbook.create_sheet('Integrity')
    _add_integrity_sheet(session, integrity_sheet)

    buckets_sheet = workbook.create_sheet('Timeline')
    buckets_sheet.append(
        [
            'Start seconds',
            'End seconds',
            'Events',
            'Point events',
            'State changes',
            'Annotations',
            'Top labels',
        ]
    )
    for bucket in build_timeline_buckets(session):
        buckets_sheet.append(
            [
                bucket['start_seconds'],
                bucket['end_seconds'],
                bucket['event_count'],
                bucket['point_count'],
                bucket['state_change_count'],
                bucket['annotation_count'],
                ', '.join(f'{name} ({count})' for name, count in bucket['labels'].items()),
            ]
        )

    _autosize_workbook(workbook)
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="session_{session.pk}_events.xlsx"'
    workbook.save(response)
    return response


def _add_integrity_sheet(session, integrity_sheet):
    integrity = build_integrity_report(session)
    integrity_sheet.append(['Issue count', integrity['issue_count']])
    integrity_sheet.append([])
    integrity_sheet.append(['Severity', 'Message'])
    for item in integrity['issues']:
        integrity_sheet.append([item['severity'], item['message']])


def _add_interval_sheet(workbook, session):
    intervals_sheet = workbook.create_sheet('Intervals')
    intervals_sheet.append(
        [
            'Category',
            'Behavior',
            'Mode',
            'Interval count',
            'Mean interval seconds',
            'Min interval seconds',
            'Max interval seconds',
        ]
    )
    for row in build_interval_rows(session):
        intervals_sheet.append(
            [
                row['category'],
                row['name'],
                row['mode'],
                row['interval_count'],
                row['mean_interval_seconds'],
                row['min_interval_seconds'],
                row['max_interval_seconds'],
            ]
        )


def _add_session_statistics_sheet(session, workbook):
    stats = build_statistics(session)
    stats_sheet = workbook.create_sheet('Summary')
    stats_sheet.append(['Session', session.title])
    stats_sheet.append([OBSERVED_SPAN_SECONDS_LABEL, stats['observed_span_seconds']])
    stats_sheet.append(['Event count', stats['session_event_count']])
    stats_sheet.append(['Annotation count', stats['annotation_count']])
    stats_sheet.append([POINT_COUNT_LABEL, stats['point_event_count']])
    stats_sheet.append(['Open state count', stats['open_state_count']])
    stats_sheet.append(['State duration seconds', stats['state_duration_seconds']])
    stats_sheet.append(
        [SYNCED_VIDEOS_LABEL, ', '.join(video.title for video in session.all_videos_ordered)]
    )
    stats_sheet.append([])
    stats_sheet.append(
        [
            'Category',
            'Behavior',
            'Mode',
            POINT_COUNT_LABEL,
            'Start count',
            'Stop count',
            'Segments',
            'Total duration seconds',
            'Occupancy %',
            'Open',
        ]
    )
    for row in stats['rows']:
        stats_sheet.append(
            [
                row['category'],
                row['name'],
                row['mode'],
                row['point_count'],
                row['start_count'],
                row['stop_count'],
                row['segment_count'],
                row['total_duration_seconds'],
                row['occupancy_percent'],
                'yes' if row['is_open'] else 'no',
            ]
        )
