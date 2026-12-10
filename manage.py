#!/usr/bin/env python
"""Run Django management commands for this installation."""

import os
import sys

try:
    from django.core.management import execute_from_command_line
except ImportError as exc:
    raise ImportError(
        "Couldn't import Django. Are you sure it's installed and available on your "
        'PYTHONPATH environment variable? Did you forget to activate a virtual environment?'
    ) from exc


def main() -> None:
    """Dispatch command-line arguments using the project settings."""
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
