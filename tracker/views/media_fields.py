"""Resolve media metadata for observation exchange formats."""

from __future__ import annotations

from tracker.models import ObservationSession

from .intervals import (
    _format_seconds_token,
)
from .media import (
    _relative_media_path,
    build_media_analysis,
)
from .timecodes import (
    _decimal,
    _normalize_frame_rate_token,
    _session_duration,
)


def _session_variable_value(session: ObservationSession, aliases: set[str]) -> str:
    for value in session.variable_values.select_related('definition').all():
        label = value.definition.label.casefold().replace(' ', '_')
        if label in aliases and str(value.value).strip():
            return str(value.value).strip()
    return ''


def _session_frame_rate_value(session: ObservationSession) -> float | None:
    raw_value = _session_variable_value(session, {'fps', 'frame_rate', 'framerate', 'fps_frame_s'})
    if raw_value:
        parsed = _normalize_frame_rate_token(raw_value)
        return float(parsed) if parsed > 0 else None
    for item in build_media_analysis(session):
        waveform = item.get('waveform')
        if isinstance(waveform, dict) and waveform.get('frame_rate'):
            return float(waveform['frame_rate'])
    return None


def _session_media_duration_value(session: ObservationSession) -> float:
    raw_value = _session_variable_value(
        session,
        {'duration', 'duration_s', 'duration_seconds', 'media_duration', 'media_duration_s'},
    )
    if raw_value:
        duration = _decimal(raw_value, default='0')
        if duration > 0:
            return float(duration)
    for item in build_media_analysis(session):
        waveform = item.get('waveform')
        if isinstance(waveform, dict) and waveform.get('duration_seconds'):
            return float(waveform['duration_seconds'])
    return float(_session_duration(session))


def _session_source_label(session: ObservationSession) -> str:
    paths = [
        _relative_media_path(video) or video.title
        for video in session.all_videos_ordered
        if video is not None
    ]
    return ', '.join(paths) if paths else 'Live observation'


def _boris_media_source_fields(session: ObservationSession) -> tuple[str, str, str, str]:
    """Return BORIS tabular source, per-media duration, FPS, and event media name."""
    if session.session_kind == ObservationSession.KIND_LIVE:
        return 'Live observation', 'NA', 'NA', 'NA'
    media_paths = [
        _relative_media_path(video)
        for video in session.all_videos_ordered
        if _relative_media_path(video)
    ]
    if not media_paths:
        return 'Media file(s)', 'NA', 'NA', 'Not found'
    source = '|'.join(f'player #{index}:{path}' for index, path in enumerate(media_paths, start=1))
    duration = _session_media_duration_value(session)
    duration_token = ';'.join(
        _format_seconds_token(duration) if duration else 'NA' for _path in media_paths
    )
    fps = _session_frame_rate_value(session)
    fps_token = ';'.join(f'{fps:.3f}' if fps else 'NA' for _path in media_paths)
    return source, duration_token, fps_token, media_paths[0]
