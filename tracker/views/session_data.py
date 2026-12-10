"""Build session documents and synchronize linked videos."""

from __future__ import annotations

from pathlib import Path

from tracker.models import ObservationSession, SessionVideoLink

from .constants import (
    BORIS_LATEST_COMPATIBLE_VERSION,
)
from .ethograms import (
    build_ethogram_payload,
)
from .events import (
    serialize_annotation,
    serialize_segment,
)
from .media import (
    _media_kind_from_name,
    _relative_media_path,
)
from .media_fields import (
    _session_frame_rate_value,
    _session_media_duration_value,
    _session_source_label,
)


def _sync_session_videos(session: ObservationSession, additional_videos):
    video_ids = []
    if session.video_id:
        video_ids.append(session.video_id)
    for video in additional_videos:
        if video.pk != session.video_id and video.pk not in video_ids:
            video_ids.append(video.pk)
    if not video_ids:
        SessionVideoLink.objects.filter(session=session).delete()
        return
    SessionVideoLink.objects.filter(session=session).exclude(video_id__in=video_ids).delete()
    for index, video_id in enumerate(video_ids):
        SessionVideoLink.objects.update_or_create(
            session=session,
            video_id=video_id,
            defaults={'sort_order': index},
        )


def build_boris_like_payload(session: ObservationSession) -> dict:  # pragma: no cover
    """Serialize one observation using the BORIS-compatible exchange schema."""
    primary_video = session.all_videos_ordered[0] if session.all_videos_ordered else None
    media_paths = [
        _relative_media_path(video)
        for video in session.all_videos_ordered
        if _relative_media_path(video)
    ]
    image_paths = [path for path in media_paths if _media_kind_from_name(path) == 'image']
    picture_directory = None
    if image_paths:
        parents = {str(Path(path).parent).replace('\\', '/') for path in image_paths}
        if len(parents) == 1:
            picture_directory = next(iter(parents))
    return {
        'schema': 'boris-observation-v3',
        'source_application': 'PyBehaviorLog',
        'boris_compatibility_target': BORIS_LATEST_COMPATIBLE_VERSION,
        'project_name': session.project.name,
        'ethogram': build_ethogram_payload(session.project),
        'workflow_status': session.workflow_status,
        'review_notes': session.review_notes,
        'variables': {item.definition.label: item.value for item in session.variable_values.all()},
        'observations': [
            {
                'title': session.title,
                'primary_video': session.primary_label,
                'primary_media_path': _relative_media_path(primary_video),
                'synced_videos': [video.title for video in session.all_videos_ordered],
                'media_paths': media_paths,
                'image_paths': image_paths,
                'picture_directory': picture_directory,
                'media_info': {
                    'duration_seconds': _session_media_duration_value(session),
                    'fps': _session_frame_rate_value(session),
                    'source': _session_source_label(session),
                },
                'observer': session.observer.username if session.observer else None,
                'events': [
                    {
                        'time': float(event.timestamp_seconds),
                        'behavior': event.behavior.name,
                        'event_kind': event.event_kind,
                        'modifiers': list(
                            event.modifiers.order_by('sort_order', 'name').values_list(
                                'name', flat=True
                            )
                        ),
                        'comment': event.comment,
                        'frame_index': event.frame_index,
                        'subjects': [subject.name for subject in event.all_subjects_ordered],
                    }
                    for event in session.events.all()
                ],
                'annotations': [serialize_annotation(item) for item in session.annotations.all()],
                'segments': [
                    serialize_segment(item)
                    for item in session.segments.select_related('assignee', 'reviewer').all()
                ],
            }
        ],
    }
