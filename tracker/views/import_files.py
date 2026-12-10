"""Detect and load supported session import files."""

from __future__ import annotations

import csv
import io
import json
import re
import shlex
import zipfile

from django.utils.translation import gettext as _
from openpyxl import load_workbook

from tracker.models import ObservationSession

from .constants import (
    CSV_EXTENSION,
    JSON_EXTENSION,
    TSV_EXTENSION,
    XLSX_EXTENSION,
)
from .import_values import (
    _normalize_import_header,
)
from .native_import import (
    _is_native_boris_project_payload,
    normalize_native_boris_project_payload,
)
from .tabular_import import (
    parse_tabular_session_rows,
)
from .text_import import (
    parse_cowlog_results_text,
)
from .timecodes import (
    _decimal,
)


def _first_import_content_line(text_payload: str, *, skip_cowlog_metadata: bool = False) -> str:
    for raw_line in text_payload.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if skip_cowlog_metadata and line.startswith(('#', ';')):
            continue
        return line
    return ''


def _line_starts_with_import_time(line: str) -> bool:
    line = line.strip()
    if not line or line.startswith(('#', ';')):
        return False
    if '\t' in line:
        token = line.split('\t', 1)[0].strip()
    else:
        smpte_semicolon_match = re.match(r'\d{1,3}:\d{1,2}:\d{1,2};\d{1,3}(?=$|[\s,;])', line)
        if smpte_semicolon_match:
            token = smpte_semicolon_match.group(0)
        elif ';' in line and line.count(';') >= 2:
            token = line.split(';', 1)[0].strip()
        else:
            try:
                parts = shlex.split(line)
            except ValueError:
                parts = line.split()
            token = parts[0].strip() if parts else ''
    if not token:
        return False
    return not _decimal(token, default='NaN').is_nan()


def _looks_like_tabular_import_header(line: str) -> bool:
    if not line or not any(delimiter in line for delimiter in (',', ';', '\t')):
        return False
    if '\t' in line:
        delimiter = '\t'
    elif line.count(';') >= line.count(','):
        delimiter = ';'
    else:
        delimiter = ','
    try:
        headers = next(csv.reader([line], delimiter=delimiter))
    except (csv.Error, StopIteration):
        return False
    normalized_headers = {_normalize_import_header(header) for header in headers if header}
    time_headers = {
        'time',
        'time_s',
        'timestamp',
        'timestamp_seconds',
        'start',
        'start_s',
        'start_time',
        'elapsed_time',
        'media_time',
    }
    behavior_headers = {'behavior', 'code', 'behavior_code', 'event', 'behavior_name'}
    note_headers = {'annotation', 'note', 'text'}
    interval_headers = {
        'stop',
        'stop_s',
        'end',
        'end_s',
        'stop_time',
        'end_time',
        'duration',
        'duration_s',
        'duration_seconds',
    }
    return bool(
        normalized_headers & time_headers
        and normalized_headers & (behavior_headers | note_headers | interval_headers)
    )


def _trim_tabular_preamble(text_payload: str) -> str:
    lines = text_payload.splitlines()
    for index, line in enumerate(lines):
        if _looks_like_tabular_import_header(line):
            return '\n'.join(lines[index:])
    return text_payload


def _find_tabular_header_row(rows: list[tuple | list]) -> int:
    for index, row in enumerate(rows):
        header_line = '\t'.join('' if value is None else str(value) for value in row)
        if _looks_like_tabular_import_header(header_line):
            return index
    return 0


def parse_tabular_session_file(
    session: ObservationSession, uploaded_file, raw_bytes: bytes, *, strict: bool = False
) -> tuple[dict, dict]:
    """Parse CSV/TSV/XLSX tabular imports modeled on BORIS tabular exports."""
    filename = str(getattr(uploaded_file, 'name', '') or '').lower()
    if filename.endswith(XLSX_EXTENSION):
        row_dicts = _read_workbook_rows(raw_bytes)
        return parse_tabular_session_rows(
            session, row_dicts, source_format='boris-tabular-xlsx-v1', strict=strict
        )

    try:
        text_payload = raw_bytes.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ValueError(_('The uploaded tabular file is not valid UTF-8 text.')) from exc
    rows, source_format = _read_delimited_rows(text_payload, filename)
    return parse_tabular_session_rows(session, rows, source_format=source_format, strict=strict)


def _read_delimited_rows(text_payload, filename):
    text_payload = _trim_tabular_preamble(text_payload)
    first_line = _first_import_content_line(text_payload)
    has_tab_delimiter = bool(first_line and '\t' in first_line)
    delimiter = '\t' if has_tab_delimiter or filename.endswith(TSV_EXTENSION) else ','
    if delimiter == ',' and ';' in first_line and first_line.count(';') >= first_line.count(','):
        delimiter = ';'
    reader = csv.DictReader(io.StringIO(text_payload), delimiter=delimiter)
    if not reader.fieldnames:
        raise ValueError(_('The uploaded tabular file does not contain a header row.'))
    rows = []
    for row in reader:
        rows.append({str(key): value for key, value in row.items() if key is not None})
    source_format = 'boris-tabular-tsv-v1' if delimiter == '	' else 'boris-tabular-csv-v1'
    return rows, source_format


def _read_workbook_rows(raw_bytes):
    workbook = load_workbook(io.BytesIO(raw_bytes), data_only=True)
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    if not rows:
        raise ValueError(_('The uploaded workbook is empty.'))
    header_index = _find_tabular_header_row(rows)
    headers = [_normalize_import_header(value) for value in rows[header_index]]
    row_dicts = []
    for row in rows[header_index + 1 :]:
        row_dicts.append(
            {headers[index]: row[index] for index in range(min(len(headers), len(row)))}
        )
    return row_dicts


def load_session_import_payload(
    uploaded_file, session: ObservationSession, *, strict: bool = False
) -> tuple[dict, dict]:
    """Load session payloads from PyBehaviorLog/BORIS JSON, tabular imports, or CowLog text exports."""
    raw_bytes = uploaded_file.read()
    report = {'warnings': []}
    filename = str(getattr(uploaded_file, 'name', '') or '').lower()
    buffer = io.BytesIO(raw_bytes)
    if zipfile.is_zipfile(buffer):
        with zipfile.ZipFile(buffer) as archive:
            names = archive.namelist()
            candidate = next((name for name in names if name.endswith(JSON_EXTENSION)), None)
            if candidate is None:
                raise ValueError(_('The uploaded archive does not contain a session JSON file.'))
            payload = json.loads(archive.read(candidate).decode('utf-8'))
            if _is_native_boris_project_payload(payload):
                payload = normalize_native_boris_project_payload(payload)
            report['detected_format'] = payload.get('schema', 'json')
            report['source_name'] = candidate
            return payload, report
    if filename.endswith((CSV_EXTENSION, TSV_EXTENSION, XLSX_EXTENSION)):
        report['source_hint'] = (
            'tabular_extension' if filename.endswith(XLSX_EXTENSION) else 'tabular_header_delimiter'
        )
        payload, parsed_report = parse_tabular_session_file(
            session, uploaded_file, raw_bytes, strict=strict
        )
        report.update(parsed_report)
        return payload, report
    try:
        text_payload = raw_bytes.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ValueError(
            _('The uploaded file is not valid UTF-8 text, spreadsheet, or JSON.')
        ) from exc
    stripped = text_payload.lstrip()
    if stripped.startswith(('{', '[')):
        payload = json.loads(text_payload)
        if _is_native_boris_project_payload(payload):
            payload = normalize_native_boris_project_payload(payload)
        report['detected_format'] = payload.get('schema', 'json')
        return payload, report
    first_line = _first_import_content_line(text_payload)
    first_data_line = _first_import_content_line(text_payload, skip_cowlog_metadata=True)
    if _line_starts_with_import_time(first_data_line):
        report['source_hint'] = 'cowlog_text_time_token'
        payload, parsed_report = parse_cowlog_results_text(session, text_payload, strict=strict)
        report.update(parsed_report)
        return payload, report
    if _looks_like_tabular_import_header(first_line):
        report['source_hint'] = 'tabular_header_delimiter'
        payload, parsed_report = parse_tabular_session_file(
            session, uploaded_file, raw_bytes, strict=strict
        )
        report.update(parsed_report)
        return payload, report
    report['source_hint'] = 'cowlog_text_fallback'
    payload, parsed_report = parse_cowlog_results_text(session, text_payload, strict=strict)
    report.update(parsed_report)
    return payload, report
