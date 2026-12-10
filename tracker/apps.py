"""Register the observation tracker with Django."""

from django.apps import AppConfig


class TrackerConfig(AppConfig):
    """Register the tracker and its default primary key type."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'tracker'
