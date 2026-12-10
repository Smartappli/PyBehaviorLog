"""Load the Django signing key shared by the installation's workers."""

import os
from contextlib import suppress
from pathlib import Path
from secrets import token_urlsafe
from tempfile import NamedTemporaryFile

from django.core.exceptions import ImproperlyConfigured


def _read_key(path: Path) -> str:
    value = path.read_text(encoding='ascii').strip()
    if not value:
        raise ImproperlyConfigured(f'The Django signing key file is empty: {path}')
    return value


def signing_key(directory: Path, *, debug: bool) -> str:
    """Prefer the configured secret and persist a local key for development or Compose."""
    configured = os.environ.get('DJANGO_SECRET_KEY')
    if configured and not configured.startswith(
        ('django-insecure-', 'change-this-', 'replace-with-')
    ):
        return configured
    filename = os.environ.get('PYBEHAVIORLOG_SECRET_KEY_FILE')
    if not filename and not debug:
        raise ImproperlyConfigured('DJANGO_SECRET_KEY is required in production.')
    path = Path(filename) if filename else directory / '.django-secret-key'
    try:
        return _read_key(path)
    except FileNotFoundError:
        pass
    # Publish a fully written, owner-only file. Concurrent workers read the winner.
    with NamedTemporaryFile(dir=path.parent, delete=False) as pending:
        temporary = Path(pending.name)
        pending.write(token_urlsafe(64).encode('ascii'))
    try:
        with suppress(FileExistsError):
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return _read_key(path)
