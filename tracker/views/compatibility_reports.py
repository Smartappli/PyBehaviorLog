"""Describe supported formats and fidelity for project and session exports."""

from __future__ import annotations

from django.utils.translation import gettext as _

from tracker.models import ObservationEvent, ObservationSession, Project

from .constants import BORIS_LATEST_COMPATIBLE_VERSION
from .import_values import EXTENSION_PROFILE, SUPPORTED_SCHEMA_MATRIX
from .media_fields import _session_frame_rate_value, _session_media_duration_value
from .statistics import build_statistics


def build_session_compatibility_report(session: ObservationSession) -> dict:
    """Summarize what can be exchanged with BORIS, CowLog, and CowCloud for one session."""
    stats = build_statistics(session)
    ordered_events = list(session.events.prefetch_related('modifiers', 'subjects'))
    state_event_count = sum(
        1 for event in ordered_events if event.event_kind != ObservationEvent.KIND_POINT
    )
    modifier_event_count = sum(1 for event in ordered_events if event.modifiers.exists())
    multi_subject_event_count = sum(1 for event in ordered_events if event.subjects.count() > 1)
    report = {
        'schema': 'pybehaviorlog-0.9.5-session-compatibility-report',
        'version': '0.9.5',
        'boris_compatibility_target': BORIS_LATEST_COMPATIBLE_VERSION,
        'session': session.title,
        'boris': {
            'documented_exports': [
                'json',
                'native_boris_project_boris7',
                'native_boris_project_boris8',
                'native_boris_project_boris9',
                'behavioral_sequences',
                'textgrid',
                'binary_table',
                'tabular_events',
                'aggregated_events',
                'feral_json',
                'csv',
                'tsv',
                'xlsx',
                'html',
                'sql',
            ],
            'documented_imports': [
                'native_boris_project_json',
                'json_project',
                'json_observation',
                'csv',
                'tsv',
                'xlsx',
            ],
            'ready': True,
            'warnings': [],
        },
        'cowlog': {
            'documented_exports': ['plain_text_results'],
            'documented_imports': ['plain_text_results'],
            'ready': state_event_count == 0,
            'warnings': [],
        },
        'cowcloud': {
            'documented_exports': [],
            'documented_imports': [],
            'ready': False,
            'status': 'blocked_pending_format_contract',
            'required_contract': [
                'authentication model or file exchange mechanism',
                'animal or subject identifier mapping',
                'event timestamp units and timezone rules',
                'point/state behavior semantics',
                'modifier, annotation, media, and biometric field mappings',
            ],
            'warnings': [
                _(
                    'CowCloud compatibility cannot be certified until a public API, SDK '
                    'contract, or representative import/export files are available.'
                )
            ],
        },
        'session_metrics': {
            'event_count': stats['session_event_count'],
            'annotation_count': stats['annotation_count'],
            'open_state_count': stats['open_state_count'],
            'state_event_count': state_event_count,
            'modifier_event_count': modifier_event_count,
            'multi_subject_event_count': multi_subject_event_count,
            'fps': _session_frame_rate_value(session),
            'media_duration_seconds': _session_media_duration_value(session),
        },
        'certification': {
            'roundtrip_tested_families': ['boris_observation_json', 'cowlog_plain_text_results'],
            'certified_against_built_in_corpus': True,
            'fixture_version': '0.9.1',
        },
        'extension_profile': EXTENSION_PROFILE,
    }
    if state_event_count:
        report['cowlog']['warnings'].append(
            _(
                'CowLog plain-text exports do not preserve paired state semantics with the same '
                'fidelity as BORIS JSON.'
            )
        )
    if stats['annotation_count']:
        report['cowlog']['warnings'].append(
            _('CowLog plain-text exports do not carry annotations.')
        )
    return report


def build_project_compatibility_report(project: Project) -> dict:
    """Summarize project-level exchange coverage for BORIS, CowLog, and CowCloud."""
    return {
        'schema': 'pybehaviorlog-0.9.5-project-compatibility-report',
        'version': '0.9.5',
        'boris_compatibility_target': BORIS_LATEST_COMPATIBLE_VERSION,
        'project': project.name,
        'counts': {
            'sessions': project.sessions.count(),
            'behaviors': project.behaviors.count(),
            'subjects': project.subjects.count(),
            'modifiers': project.modifiers.count(),
            'variables': project.variable_definitions.count(),
            'templates': project.observation_templates.count(),
        },
        'supported_boris_exports': [
            'project_json',
            'session_json',
            'native_boris_project_boris7',
            'native_boris_project_boris8',
            'native_boris_project_boris9',
            'behavioral_sequences',
            'textgrid',
            'binary_table',
            'tabular_events',
            'aggregated_events',
            'feral_json',
            'csv',
            'tsv',
            'xlsx',
            'html',
            'sql',
        ],
        'supported_cowlog_exports': ['plain_text_results'],
        'supported_cowcloud_exports': [],
        'supported_boris_imports': [
            'native_boris_project_json',
            'json_project',
            'json_observation',
            'csv',
            'tsv',
            'xlsx',
        ],
        'supported_cowcloud_imports': [],
        'cowcloud': {
            'ready': False,
            'status': 'blocked_pending_format_contract',
            'required_contract': [
                'SDK package name and supported Python versions',
                'deployment target type and environment variable contract',
                'project/session/entity schema',
                'event ingestion and export endpoints',
                'media and biometric data retention rules',
            ],
        },
        'supported_schema_matrix': SUPPORTED_SCHEMA_MATRIX,
        'extension_profile': EXTENSION_PROFILE,
        'notes': [
            _(
                'BORIS interoperability is strongest when using the documented JSON '
                'project/observation workflows and tabular exports.'
            ),
            _(
                'CowLog interoperability currently targets the documented plain-text coding '
                'results and keyboard/behavior conventions.'
            ),
            _(
                'CowCloud interoperability is blocked until a format, API, SDK, or '
                'representative file corpus is provided.'
            ),
        ],
        'certification': {
            'roundtrip_tested_families': [
                'boris_project_json',
                'boris_observation_json',
                'cowlog_plain_text_results',
            ],
            'certified_against_built_in_corpus': True,
            'fixture_version': '0.9.1',
        },
        'sample_session_reports': [
            build_session_compatibility_report(session)
            for session in project.sessions.all().order_by('-created_at')[:10]
        ],
    }
