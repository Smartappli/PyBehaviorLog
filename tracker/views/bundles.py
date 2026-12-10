"""Package projects and individual observations for reproducible exchange."""

from __future__ import annotations

import hashlib
import json

from django.utils import timezone
from django.utils.text import slugify

from tracker.models import Project

from .access import (
    get_accessible_session,
)
from .boris_project import (
    build_project_boris_payload,
)
from .compatibility_reports import (
    build_project_compatibility_report,
    build_session_compatibility_report,
)
from .constants import (
    BORIS_PROJECT_JSON,
)
from .ethograms import (
    build_ethogram_payload,
)
from .media import (
    _relative_media_path,
)
from .project_statistics import (
    build_project_statistics,
)
from .session_data import (
    build_boris_like_payload,
)


def build_reproducibility_bundle(project: Project) -> dict[str, bytes]:
    """Assemble a reproducible export bundle with checksums and rich metadata."""
    analytics = build_project_statistics(project)
    boris_payload = build_project_boris_payload(project)
    ethogram_payload = build_ethogram_payload(project)
    compatibility_payload = build_project_compatibility_report(project)
    files: dict[str, bytes] = {
        'ethogram.json': json.dumps(ethogram_payload, indent=2, ensure_ascii=False).encode('utf-8'),
        'analytics.json': json.dumps(analytics, indent=2, ensure_ascii=False).encode('utf-8'),
        BORIS_PROJECT_JSON: json.dumps(boris_payload, indent=2, ensure_ascii=False).encode('utf-8'),
        'compatibility_report.json': json.dumps(
            compatibility_payload, indent=2, ensure_ascii=False
        ).encode('utf-8'),
    }
    session_meta = []
    for session in project.sessions.order_by('title'):
        filename = f'sessions/{slugify(session.title) or session.pk}.json'
        accessible_session = get_accessible_session(project.owner, session.pk)
        payload = build_boris_like_payload(accessible_session)
        files[filename] = json.dumps(payload, indent=2, ensure_ascii=False).encode('utf-8')
        compatibility_name = f'sessions/{slugify(session.title) or session.pk}_compatibility.json'
        files[compatibility_name] = json.dumps(
            build_session_compatibility_report(accessible_session), indent=2, ensure_ascii=False
        ).encode('utf-8')
        session_meta.append(
            {
                'id': session.pk,
                'title': session.title,
                'filename': filename,
                'compatibility_filename': compatibility_name,
                'media_paths': [
                    _relative_media_path(video)
                    for video in accessible_session.all_videos_ordered
                    if _relative_media_path(video)
                ],
            }
        )

    manifest = {
        'schema': 'pybehaviorlog-0.9.5-bundle',
        'version': '0.9.5',
        'project': {
            'name': project.name,
            'description': project.description,
            'owner': project.owner.username,
        },
        'exported_at': timezone.now().isoformat(),
        'sessions': session_meta,
        'checksums': {name: hashlib.sha256(content).hexdigest() for name, content in files.items()},
    }
    files['manifest.json'] = json.dumps(manifest, indent=2, ensure_ascii=False).encode('utf-8')
    return files
