"""Read CowLog text results with project-specific behavior and modifier names."""

from __future__ import annotations

import shlex
from decimal import Decimal

from django.utils.translation import gettext as _

from tracker.models import Behavior, ObservationEvent, ObservationSession

from .import_values import (
    _normalize_import_header,
    _resolve_event_kind_token,
    _token_lookup_map,
)
from .timecodes import (
    _decimal,
)


def parse_cowlog_results_text(
    session: ObservationSession, raw_text: str, *, strict: bool = False
) -> tuple[dict, dict]:
    """Parse CowLog-style plain text results into a session import payload."""
    behavior_lookup = _token_lookup_map(session.project.behaviors.all())
    modifier_lookup = _token_lookup_map(session.project.modifiers.all())
    category_lookup = {item.name.casefold() for item in session.project.categories.all()}
    lines_processed = 0
    warnings: list[str] = []
    events: list[dict] = []
    annotations: list[dict] = []
    metadata: dict[str, str] = {}
    detected_frame_rate: str | None = None
    state_marker_used = False
    for line_number, raw_line in enumerate(raw_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith(';'):
            continue
        if line.startswith('#'):
            detected_frame_rate = _read_cowlog_metadata(
                line, annotations, metadata, detected_frame_rate
            )
            continue
        parts = _split_cowlog_fields(line)
        if len(parts) < 2:
            continue
        timestamp_decimal = _decimal(parts[0], default='NaN', frame_rate=detected_frame_rate)
        if timestamp_decimal.is_nan():
            continue
        timestamp = float(timestamp_decimal)
        lines_processed += 1
        tokens = parts[1:]
        behavior = behavior_lookup.get(tokens[0].casefold())
        if behavior is None:
            message = _('Line %(line)s: unknown behavior token “%(token)s”.') % {
                'line': line_number,
                'token': tokens[0],
            }
            if strict:
                raise ValueError(message)
            warnings.append(message)
            continue
        event_kind, modifier_names, subject_names, state_marker_used = _cowlog_event_fields(
            tokens, modifier_lookup, category_lookup, state_marker_used
        )
        if behavior.mode == Behavior.MODE_STATE and event_kind == ObservationEvent.KIND_POINT:
            warnings.append(
                _(
                    'Line %(line)s: state behavior %(behavior)s imported as POINT because CowLog text results do not preserve paired state markers by default.'
                )
                % {'line': line_number, 'behavior': behavior.name}
            )
        events.append(
            {
                'time': timestamp,
                'behavior': behavior.name,
                'event_kind': event_kind,
                'modifiers': modifier_names,
                'subjects': subject_names,
                'comment': '',
            }
        )
    payload = {
        'schema': 'cowlog-results-v1',
        'events': events,
        'annotations': annotations,
        'metadata': metadata,
    }
    report = {
        'detected_format': 'cowlog-results-v1',
        'line_count': lines_processed,
        'event_count': len(events),
        'annotation_count': len(annotations),
        'metadata_keys': sorted(metadata.keys()),
        'frame_rate': detected_frame_rate,
        'warnings': warnings,
        'state_marker_used': state_marker_used,
    }
    return payload, report


def _cowlog_event_fields(tokens, modifier_lookup, category_lookup, state_marker_used):
    event_kind = ObservationEvent.KIND_POINT
    modifier_names: list[str] = []
    subject_names: list[str] = []
    for token in tokens[1:]:
        lowered = token.casefold()
        resolved_kind = _resolve_event_kind_token(lowered)
        if resolved_kind is not None:
            event_kind = resolved_kind
            state_marker_used = True
            continue
        modifier = modifier_lookup.get(lowered)
        if modifier is not None:
            modifier_names.append(modifier.name)
            continue
        if lowered in category_lookup:
            continue
        subject_names.append(token)
    return event_kind, modifier_names, subject_names, state_marker_used


def _split_cowlog_fields(line):
    if '	' in line:
        raw_parts = line.split('	')
    elif ';' in line and line.count(';') >= 2:
        raw_parts = line.split(';')
    else:
        try:
            raw_parts = shlex.split(line)
        except ValueError:
            raw_parts = line.split()
    parts = [part.strip() for part in raw_parts if part and part.strip()]
    return parts


def _read_cowlog_metadata(line, annotations, metadata, detected_frame_rate):
    metadata_line = line[1:].strip()
    if metadata_line:
        metadata_parts = _split_metadata_fields(metadata_line)
        if metadata_parts and metadata_parts[0].casefold() in {'note', 'annotation'}:
            _append_cowlog_annotation(metadata_parts, annotations)
        elif metadata_parts and len(metadata_parts) > 1:
            metadata_key = _normalize_import_header(metadata_parts[0])
            if metadata_key:
                metadata_value = ' '.join(metadata_parts[1:])
                metadata[metadata_key] = metadata_value
                if metadata_key in {'fps', 'frame_rate', 'framerate'}:
                    detected_frame_rate = metadata_value
    return detected_frame_rate


def _append_cowlog_annotation(metadata_parts, annotations):
    annotation_time = (
        _decimal(metadata_parts[1], default='NaN') if len(metadata_parts) > 1 else Decimal('NaN')
    )
    if not annotation_time.is_nan():
        title = metadata_parts[2] if len(metadata_parts) > 2 else _('Imported note')
        if len(metadata_parts) > 3:
            note = ' '.join(metadata_parts[3:])
        elif len(metadata_parts) > 2:
            note = metadata_parts[2]
        else:
            note = _('Imported from CowLog metadata')
        annotations.append(
            {
                'time': float(annotation_time),
                'title': title,
                'note': note,
                'color': '#f59e0b',
            }
        )


def _split_metadata_fields(metadata_line):
    if '	' in metadata_line:
        raw_metadata_parts = metadata_line.split('	')
    else:
        try:
            raw_metadata_parts = shlex.split(metadata_line)
        except ValueError:
            raw_metadata_parts = metadata_line.split()
    metadata_parts = [part.strip() for part in raw_metadata_parts if part.strip()]
    if len(metadata_parts) == 1 and ':' in metadata_parts[0]:
        key, value = metadata_parts[0].split(':', 1)
        metadata_parts = [key.strip(), value.strip()]
    return metadata_parts
