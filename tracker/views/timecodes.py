"""Parse observation times, durations and media frame rates."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from tracker.models import ObservationEvent, ObservationSession, SessionAnnotation


def _decimal(
    value,
    default: str = '0',
    *,
    frame_rate: str | float | Decimal | None = None,
) -> Decimal:
    if isinstance(value, Decimal):
        return value
    token = str(value).strip() if value is not None else ''
    if not token:
        return Decimal(default)
    if re.fullmatch(r'\d{1,3}:\d{1,2}:\d{1,2};\d{1,3}', token):
        token = token.replace(';', ':')
    parsed_duration = _parse_iso_duration(token)
    if parsed_duration is not None:
        return parsed_duration
    parsed_timecode = _parse_colon_timecode(token, frame_rate=frame_rate)
    if parsed_timecode is not None:
        return parsed_timecode
    try:
        return Decimal(token.replace(',', '.'))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _duration_from_hms(hours: Decimal, minutes: Decimal, seconds: Decimal) -> Decimal:
    return (hours * Decimal('3600')) + (minutes * Decimal('60')) + seconds


def _parse_iso_duration(token: str) -> Decimal | None:
    iso_match = re.fullmatch(
        r'(?i)pt(?:(?P<hours>\d+)h)?(?:(?P<minutes>\d+)m)?(?:(?P<seconds>\d+(?:[.,]\d+)?)s)?',
        token,
    )
    if not iso_match or not any(iso_match.groupdict().values()):
        return None
    hours = Decimal(iso_match.group('hours') or '0')
    minutes = Decimal(iso_match.group('minutes') or '0')
    seconds = Decimal((iso_match.group('seconds') or '0').replace(',', '.'))
    return _duration_from_hms(hours, minutes, seconds)


def _parse_colon_timecode(
    token: str, *, frame_rate: str | float | Decimal | None = None
) -> Decimal | None:
    if ':' not in token:
        return None
    parts = list(map(str.strip, token.split(':')))
    if len(parts) not in {2, 3, 4} or not all(parts):
        return None
    try:
        if len(parts) == 2:
            return _duration_from_hms(
                Decimal('0'), Decimal(parts[0]), Decimal(parts[1].replace(',', '.'))
            )
        hours = Decimal(parts[0])
        minutes = Decimal(parts[1])
        seconds = Decimal(parts[2].replace(',', '.'))
        duration = _duration_from_hms(hours, minutes, seconds)
        if len(parts) == 4:
            duration += Decimal(parts[3]) / _normalize_frame_rate_token(frame_rate)
        return duration
    except (InvalidOperation, TypeError, ValueError):
        return None


def _session_duration(
    session: ObservationSession, duration_hint: str | float | Decimal | None = None
) -> Decimal:
    duration = _decimal(duration_hint, default='0')
    if duration > 0:
        return duration
    last_event = (
        ObservationEvent.objects.filter(session=session).order_by('-timestamp_seconds').first()
    )
    last_annotation = (
        SessionAnnotation.objects.filter(session=session).order_by('-timestamp_seconds').first()
    )
    candidates = [Decimal('0')]
    if last_event is not None:
        candidates.append(last_event.timestamp_seconds)
    if last_annotation is not None:
        candidates.append(last_annotation.timestamp_seconds)
    return max(candidates)


def _append_note_line(existing: str | None, line: str, *, max_length: int = 2000) -> str:
    """Append one note line while avoiding duplicate entries."""
    current = (existing or '').strip()
    candidate = (line or '').strip()
    if not candidate:
        return current[:max_length]
    lines = [item.strip() for item in current.splitlines() if item.strip()]
    if candidate in lines:
        return '\n'.join(lines)[:max_length]
    lines.append(candidate)
    return '\n'.join(lines)[:max_length]


def _first_decimal_text(value: str) -> str | None:
    token: list[str] = []
    saw_digit = False
    saw_separator = False
    for char in value:
        if char.isdigit():
            token.append(char)
            saw_digit = True
        elif char in '+-' and not token:
            token.append(char)
        elif char in '.,' and saw_digit and not saw_separator:
            token.append(char)
            saw_separator = True
        elif saw_digit:
            break
        elif token:
            token = []
    return ''.join(token) if saw_digit else None


def _normalize_frame_rate_token(value: str | float | Decimal | None) -> Decimal:
    """Return a positive frame rate value parsed from tokens like '29.97 fps'."""
    if value is None:
        return Decimal('25')
    if isinstance(value, Decimal):
        return value if value > 0 else Decimal('25')
    token = str(value).strip()
    if '/' in token:
        numerator_text, _, denominator_text = token.partition('/')
        numerator_token = _first_decimal_text(numerator_text)
        denominator_token = _first_decimal_text(denominator_text)
        if numerator_token and denominator_token:
            numerator = _decimal(numerator_token.replace(',', '.'), default='25')
            denominator = _decimal(denominator_token.replace(',', '.'), default='1')
            if denominator > 0 and numerator > 0:
                return numerator / denominator
    decimal_token = _first_decimal_text(token)
    if not decimal_token:
        return Decimal('25')
    parsed = _decimal(decimal_token, default='25')
    return parsed if parsed > 0 else Decimal('25')
