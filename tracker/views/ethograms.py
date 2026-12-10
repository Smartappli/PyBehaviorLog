"""Export and import ethogram definitions and subject catalogs."""

from __future__ import annotations

from django.db import transaction

from tracker.models import (
    Behavior,
    BehaviorCategory,
    IndependentVariableDefinition,
    Modifier,
    ObservationEvent,
    Project,
    Subject,
    SubjectGroup,
)

from .import_values import _coerce_named_items, _is_supported_ethogram_schema


def build_ethogram_payload(project: Project) -> dict:  # pragma: no cover
    """Serialize a project's coding vocabulary, subjects and variables."""
    return {
        'schema': 'pybehaviorlog-0.9.5-ethogram',
        'project': {
            'name': project.name,
            'description': project.description,
            'owner': project.owner.username,
        },
        'categories': [
            {
                'name': category.name,
                'color': category.color,
                'sort_order': category.sort_order,
            }
            for category in project.categories.order_by('sort_order', 'name')
        ],
        'modifiers': [
            {
                'name': modifier.name,
                'description': modifier.description,
                'key_binding': modifier.key_binding,
                'sort_order': modifier.sort_order,
            }
            for modifier in project.modifiers.order_by('sort_order', 'name')
        ],
        'subject_groups': [
            {
                'name': group.name,
                'description': group.description,
                'color': group.color,
                'sort_order': group.sort_order,
            }
            for group in project.subject_groups.order_by('sort_order', 'name')
        ],
        'subjects': [
            {
                'name': subject.name,
                'description': subject.description,
                'key_binding': subject.key_binding,
                'color': subject.color,
                'sort_order': subject.sort_order,
                'groups': [group.name for group in subject.groups.order_by('sort_order', 'name')],
            }
            for subject in project.subjects.order_by('sort_order', 'name')
        ],
        'variables': [
            {
                'label': definition.label,
                'description': definition.description,
                'value_type': definition.value_type,
                'set_values': definition.set_values,
                'default_value': definition.default_value,
                'sort_order': definition.sort_order,
            }
            for definition in project.variable_definitions.order_by('sort_order', 'label')
        ],
        'behaviors': [
            {
                'name': behavior.name,
                'description': behavior.description,
                'key_binding': behavior.key_binding,
                'color': behavior.color,
                'mode': behavior.mode,
                'sort_order': behavior.sort_order,
                'category': behavior.category.name if behavior.category else None,
            }
            for behavior in project.behaviors.select_related('category').order_by(
                'sort_order', 'name'
            )
        ],
    }


@transaction.atomic
def import_ethogram_payload(
    project: Project, payload: dict, replace_existing: bool = False
) -> tuple[int, int, int]:  # pragma: no cover
    """Restore the coding vocabulary and return counts of newly created definitions."""
    if not _is_supported_ethogram_schema(payload.get('schema')):
        raise ValueError('Unsupported JSON schema.')

    if replace_existing and (
        project.sessions.exists()
        or ObservationEvent.objects.filter(session__project=project).exists()
    ):
        raise ValueError(
            'Full replacement is blocked because the project already contains sessions or events.'
        )

    if replace_existing:
        project.behaviors.all().delete()
        project.modifiers.all().delete()
        project.categories.all().delete()
        project.subjects.all().delete()
        project.subject_groups.all().delete()
        project.variable_definitions.all().delete()

    category_map: dict[str, BehaviorCategory] = {
        category.name: category for category in project.categories.all()
    }
    subject_group_map: dict[str, SubjectGroup] = {
        group.name: group for group in project.subject_groups.all()
    }
    modifier_count = 0
    category_count = 0

    for item in _coerce_named_items(payload.get('categories')):
        category, created = BehaviorCategory.objects.update_or_create(
            project=project,
            name=item['name'],
            defaults={
                'color': item.get('color', '#0f766e'),
                'sort_order': int(item.get('sort_order', 0)),
            },
        )
        category_map[category.name] = category
        if created:
            category_count += 1

    _import_ethogram_subjects(payload, project, subject_group_map)

    import_variable_definitions(payload, project)

    for item in _coerce_named_items(payload.get('modifiers')):
        _, created = Modifier.objects.update_or_create(
            project=project,
            name=item['name'],
            defaults={
                'description': item.get('description', ''),
                'key_binding': (item.get('key_binding') or item.get('key') or '')[0:1].upper(),
                'sort_order': int(item.get('sort_order', 0)),
            },
        )
        if created:
            modifier_count += 1

    behavior_count = _import_ethogram_behaviors(payload, project, category_map)
    return category_count, modifier_count, behavior_count


def _import_ethogram_behaviors(payload, project, category_map):
    behavior_count = 0
    for item in _coerce_named_items(payload.get('behaviors')):
        category_name = item.get('category')
        if isinstance(category_name, dict):
            category_name = category_name.get('name')
        category = category_map.get(category_name) if category_name else None
        _, created = Behavior.objects.update_or_create(
            project=project,
            name=item['name'],
            defaults={
                'category': category,
                'description': item.get('description', ''),
                'key_binding': (item.get('key_binding') or item.get('key') or '')[0:1].upper(),
                'color': item.get('color', '#2563eb'),
                'mode': item.get('mode', Behavior.MODE_POINT),
                'sort_order': int(item.get('sort_order', 0)),
            },
        )
        if created:
            behavior_count += 1
    return behavior_count


def import_variable_definitions(payload, project, *, stringify_default=False):
    """Load project variable definitions and count newly created records."""
    variable_count = 0
    for item in _coerce_named_items(
        payload.get('variables') or payload.get('independent_variables'), label_mode=True
    ):
        default = item.get('default_value', '')
        _definition, created = IndependentVariableDefinition.objects.update_or_create(
            project=project,
            label=item.get('label') or item.get('name') or item.get('code'),
            defaults={
                'description': item.get('description', ''),
                'value_type': item.get('value_type', IndependentVariableDefinition.TYPE_TEXT),
                'set_values': (
                    ', '.join(item.get('set_values', []))
                    if isinstance(item.get('set_values'), list)
                    else item.get('set_values', '')
                ),
                'default_value': str(default) if stringify_default else default,
                'sort_order': int(item.get('sort_order', 0)),
            },
        )
        variable_count += int(created)
    return variable_count


def _import_ethogram_subjects(payload, project, subject_group_map):
    for item in _coerce_named_items(payload.get('subject_groups') or payload.get('groups')):
        group, _created = SubjectGroup.objects.update_or_create(
            project=project,
            name=item['name'],
            defaults={
                'description': item.get('description', ''),
                'color': item.get('color', '#7c3aed'),
                'sort_order': int(item.get('sort_order', 0)),
            },
        )
        subject_group_map[group.name] = group

    for item in _coerce_named_items(payload.get('subjects')):
        subject, _ = Subject.objects.update_or_create(
            project=project,
            name=item['name'],
            defaults={
                'description': item.get('description', ''),
                'key_binding': (item.get('key_binding') or '')[:1].upper(),
                'color': item.get('color', '#9333ea'),
                'sort_order': int(item.get('sort_order', 0)),
            },
        )
        groups = [
            subject_group_map[name] for name in item.get('groups', []) if name in subject_group_map
        ]
        subject.groups.set(groups)
