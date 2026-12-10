"""Release metadata and health responses for deployment tooling."""

from __future__ import annotations

import os

from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from tracker.dealhost import build_dealhost_runtime_manifest

from .constants import (
    BORIS_LATEST_COMPATIBLE_VERSION,
)


def build_release_metadata() -> dict:
    """Return a small machine-readable release description for health and ops tooling."""
    return {
        'application': 'PyBehaviorLog',
        'version': '0.9.5',
        'django_target': '6.0.5',
        'python_minimum': '3.13',
        'asgi': True,
        'server': 'granian',
        'database': 'postgresql 18',
        'cache': 'redis 8',
        'languages': ['en', 'ar', 'zh-hans', 'es', 'fr', 'ru'],
        'deployment_profiles': ['docker-compose', 'container-paas', 'dealhost-container'],
        'boris_compatibility_target': BORIS_LATEST_COMPATIBLE_VERSION,
        'dealhost': build_dealhost_runtime_manifest(os.environ),
    }


@require_GET
def healthcheck(request):
    """Return the application status for container health probes."""
    metadata = build_release_metadata()
    return JsonResponse(
        {
            'status': 'ok',
            'service': metadata['application'],
            'version': metadata['version'],
            'time': timezone.now().isoformat(),
        }
    )


@require_GET
def release_metadata_json(request):
    """Expose machine-readable release and deployment metadata."""
    return JsonResponse(build_release_metadata())
