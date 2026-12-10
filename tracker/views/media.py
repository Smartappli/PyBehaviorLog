"""Locate imported media and summarize audio or image sequences."""

from __future__ import annotations

import math
import re
import wave
from pathlib import Path

from django.utils.translation import gettext as _

from tracker.models import ObservationSession, Project, VideoAsset


def _relative_media_path(video: VideoAsset | None) -> str | None:
    """Return a storage-relative media path for interoperability exports."""
    if video is None or not getattr(video, 'file', None):
        return None
    name = str(video.file.name or '').replace('\\', '/')
    return name or None


def _media_title_from_path(value: str | None) -> str:
    token = str(value or '').strip().replace('\\', '/')
    if not token:
        return ''
    return Path(token).name or token


def _is_safe_import_media_path(value: str | None) -> bool:
    token = str(value or '').strip().replace('\\', '/')
    if not token or token.startswith('/'):
        return False
    if re.match(r'^[a-zA-Z]:/', token):
        return False
    return '..' not in Path(token).parts


def _choose_unique_shortcut(name: str, used: set[str]) -> str:
    for char in str(name or '').upper():
        if char.isalnum() and char not in used:
            used.add(char)
            return char
    for char in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789':
        if char not in used:
            used.add(char)
            return char
    return ''


def _get_or_create_imported_video(
    project: Project, *, title: str, media_path: str | None
) -> VideoAsset | None:
    title = (title or _media_title_from_path(media_path))[:200]
    if not title:
        return None
    existing = project.videos.filter(title=title).first()
    if existing is not None:
        return existing
    if not _is_safe_import_media_path(media_path):
        return None
    return VideoAsset.objects.create(
        project=project,
        title=title,
        file=str(media_path or title).replace('\\', '/'),
        notes=_('Imported from BORIS project metadata.'),
    )


def _resolve_storage_path(video: VideoAsset | None) -> Path | None:
    """Resolve a local filesystem path when the file is available on local storage."""
    if video is None or not getattr(video, 'file', None):
        return None
    candidate = getattr(video.file, 'path', None)
    if not candidate:
        return None
    try:
        return Path(candidate)
    except (TypeError, ValueError):
        return None


def _media_kind_from_name(name: str | None) -> str:
    suffix = Path(name or '').suffix.lower()
    if suffix in {'.wav', '.mp3', '.flac', '.ogg', '.m4a'}:
        return 'audio'
    if suffix in {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.tif', '.tiff'}:
        return 'image'
    if suffix in {'.mp4', '.webm', '.mov', '.avi', '.mkv', '.m4v'}:
        return 'video'
    return 'file'


def _downsample(values: list[float], target_points: int) -> list[float]:
    if len(values) <= target_points:
        return values
    bucket_size = max(len(values) // target_points, 1)
    results: list[float] = []
    for start in range(0, len(values), bucket_size):
        chunk = values[start : start + bucket_size]
        if not chunk:
            continue
        results.append(round(sum(chunk) / len(chunk), 6))
    return results[:target_points]


def _wav_visual_summary(
    file_path: Path, *, points: int = 96, spectrogram_columns: int = 24, spectrogram_rows: int = 8
) -> dict:
    """Build a lightweight waveform and coarse spectrogram for WAV files using stdlib only."""
    try:
        with wave.open(str(file_path), 'rb') as wav_file:
            channels = max(wav_file.getnchannels(), 1)
            sample_width = wav_file.getsampwidth()
            frame_rate = wav_file.getframerate() or 1
            frame_count = wav_file.getnframes()
            raw_frames = wav_file.readframes(frame_count)
    except (wave.Error, OSError):
        return {'available': False, 'reason': 'unreadable'}

    if sample_width not in {1, 2, 4} or not raw_frames:
        return {'available': False, 'reason': 'unsupported'}

    samples = _decode_wav_samples(sample_width, channels, raw_frames)

    if not samples:
        return {'available': False, 'reason': 'empty'}

    waveform = _downsample([abs(sample) for sample in samples], points)

    # Coarse spectrogram using a tiny DFT over evenly spaced windows.
    spectrogram = _wav_spectrogram(samples, spectrogram_columns, spectrogram_rows)

    return {
        'available': True,
        'duration_seconds': round(frame_count / frame_rate, 3),
        'frame_rate': frame_rate,
        'channels': channels,
        'waveform': waveform,
        'spectrogram': spectrogram,
    }


def _wav_spectrogram(samples, spectrogram_columns, spectrogram_rows):
    # Coarse spectrogram using a tiny DFT over evenly spaced windows.
    window_size = min(256, max(64, len(samples) // max(spectrogram_columns, 1) or 64))
    spectrogram: list[list[float]] = []
    if window_size < 8:
        window_size = min(len(samples), 8)
    max_start = max(len(samples) - window_size, 0)
    column_starts = [
        int(round(max_start * index / max(spectrogram_columns - 1, 1)))
        for index in range(spectrogram_columns)
    ]
    frequency_bins = [
        1 + index * max(window_size // (2 * spectrogram_rows), 1)
        for index in range(spectrogram_rows)
    ]
    for start in column_starts:
        window = samples[start : start + window_size]
        if len(window) < window_size:
            window = window + [0.0] * (window_size - len(window))
        _append_spectrum_column(frequency_bins, window, window_size, spectrogram)
    return spectrogram


def _append_spectrum_column(frequency_bins, window, window_size, spectrogram):
    column: list[float] = []
    for bin_index in frequency_bins:
        real = 0.0
        imag = 0.0
        for sample_index, sample in enumerate(window):
            angle = 2 * math.pi * bin_index * sample_index / max(window_size, 1)
            real += sample * math.cos(angle)
            imag -= sample * math.sin(angle)
        magnitude = (real * real + imag * imag) ** 0.5 / max(window_size, 1)
        column.append(round(magnitude, 6))
    peak = max(column, default=1.0) or 1.0
    spectrogram.append([round(value / peak, 6) for value in column])


def _decode_wav_samples(sample_width, channels, raw_frames):
    step = sample_width * channels
    samples: list[float] = []
    for index in range(0, len(raw_frames), step):
        chunk = raw_frames[index : index + sample_width]
        if len(chunk) < sample_width:
            break
        signed = sample_width != 1
        value = int.from_bytes(chunk, byteorder='little', signed=signed)
        if sample_width == 1:
            value -= 128
            scale = 128.0
        else:
            scale = float(2 ** (sample_width * 8 - 1))
        samples.append(max(min(value / scale, 1.0), -1.0))
    return samples


def _image_sequence_summary(file_path: Path | None, *, limit: int = 12) -> dict:
    """Describe a likely image sequence around a local image file."""
    if file_path is None or not file_path.exists() or not file_path.is_file():
        return {'available': False, 'reason': 'missing'}
    suffix = file_path.suffix.lower()
    if suffix not in {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.tif', '.tiff'}:
        return {'available': False, 'reason': 'not-image'}
    parent = file_path.parent
    stem = file_path.stem
    prefix = stem.rstrip('0123456789').casefold()
    siblings = []
    for candidate in sorted(parent.iterdir()):
        if not candidate.is_file():
            continue
        if candidate.suffix.lower() != suffix:
            continue
        candidate_stem = candidate.stem.casefold()
        suffix_part = candidate_stem[len(prefix) :]
        if prefix and (
            not candidate_stem.startswith(prefix) or (suffix_part and not suffix_part.isdigit())
        ):
            continue
        siblings.append(candidate.name)
    if file_path.name not in siblings:
        siblings.insert(0, file_path.name)
    index = siblings.index(file_path.name) if file_path.name in siblings else 0
    start = max(index - limit // 2, 0)
    end = min(start + limit, len(siblings))
    preview = siblings[start:end]
    return {
        'available': True,
        'directory': str(parent),
        'relative_directory': parent.name,
        'sequence_count': len(siblings),
        'current_index': index,
        'preview_files': preview,
    }


def build_media_analysis(session: ObservationSession) -> list[dict]:
    """Return media diagnostics for synced sources, including relative paths and audio summaries."""
    rows: list[dict] = []
    for video in session.all_videos_ordered:
        relative_path = _relative_media_path(video)
        storage_path = _resolve_storage_path(video)
        item = {
            'id': video.id,
            'title': video.title,
            'relative_path': relative_path,
            'media_kind': _media_kind_from_name(relative_path),
            'file_exists': bool(storage_path and storage_path.exists()),
            'size_bytes': storage_path.stat().st_size
            if storage_path and storage_path.exists()
            else None,
            'waveform': [],
            'spectrogram': [],
            'audio_summary': {'available': False, 'reason': 'not-audio'},
            'image_sequence': {'available': False, 'reason': 'not-image'},
        }
        if (
            item['media_kind'] == 'audio'
            and storage_path
            and storage_path.exists()
            and storage_path.suffix.lower() == '.wav'
        ):
            audio_summary = _wav_visual_summary(storage_path)
            item['audio_summary'] = audio_summary
            item['waveform'] = audio_summary.get('waveform', [])
            item['spectrogram'] = audio_summary.get('spectrogram', [])
        if item['media_kind'] == 'image':
            item['image_sequence'] = _image_sequence_summary(storage_path)
        rows.append(item)
    return rows
