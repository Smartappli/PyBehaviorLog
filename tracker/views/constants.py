"""Shared labels and format identifiers for observation views."""

from __future__ import annotations

from dataclasses import dataclass

from tracker.models import ObservationEvent

ALL_SUBJECTS_LABEL = 'All subjects'
NO_FOCAL_SUBJECT_LABEL = 'No focal subject'
BORIS_PROJECT_JSON = 'boris_project.json'
BORIS_LATEST_COMPATIBLE_VERSION = '9.12.1'
BORIS_NATIVE_PROJECT_FORMAT_VERSION = '7.0'


@dataclass(frozen=True, slots=True)
class BorisNativeExportProfile:
    """Select the native fields supported by a specific BORIS version."""

    label: str
    supports_timing_fields: bool = False
    supports_media_options: bool = False


@dataclass(frozen=True, slots=True)
class BorisNativeMediaContext:
    """Classify exported media and image paths for a BORIS observation."""

    media_paths: tuple[str, ...]
    image_paths: tuple[str, ...]
    is_image_observation: bool


BORIS_NATIVE_EXPORT_PROFILES: dict[str, BorisNativeExportProfile] = {
    '7': BorisNativeExportProfile(label='BORIS 7'),
    '8': BorisNativeExportProfile(label='BORIS 8', supports_timing_fields=True),
    '9': BorisNativeExportProfile(
        label='BORIS 9', supports_timing_fields=True, supports_media_options=True
    ),
}


CSV_EXTENSION = '.csv'
DELETE_CONFIRM_TEMPLATE = 'tracker/delete_confirm.html'
INVALID_JSON_PAYLOAD = 'Invalid JSON payload.'
JSON_CONTENT_TYPE = 'application/json; charset=utf-8'
JSON_EXTENSION = '.json'
OBSERVED_SPAN_SECONDS_LABEL = 'Observed span seconds'
POINT_COUNT_LABEL = 'Point count'
PROJECT_UPDATE_ROUTE = 'tracker:project_update'
SYNCED_VIDEOS_LABEL = 'Synced videos'
TEXT_CONTENT_TYPE = 'text/plain; charset=utf-8'
TSV_EXTENSION = '.tsv'
XLSX_EXTENSION = '.xlsx'
BORIS_EVENT_KIND_LABELS = {
    ObservationEvent.KIND_POINT: 'Point event',
    ObservationEvent.KIND_START: 'State event',
    ObservationEvent.KIND_STOP: 'State event',
}


FORM_METHODS = ('GET', 'POST')
