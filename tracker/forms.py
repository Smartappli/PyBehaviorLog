"""Validate project setup, observation inputs and review actions."""

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.utils.translation import gettext_lazy as _

from .models import (
    Behavior,
    BehaviorCategory,
    IndependentVariableDefinition,
    KeyboardProfile,
    Modifier,
    ObservationSegment,
    ObservationSession,
    ObservationTemplate,
    ObservationVariableValue,
    Project,
    ProjectMembership,
    Subject,
    SubjectGroup,
    VideoAsset,
)

User = get_user_model()
KEY_BINDING_LABEL = _('Key binding')
SORT_ORDER_LABEL = _('Sort order')


class SignUpForm(UserCreationForm):
    """Create a user account with the fields offered by the registration page."""

    email = forms.EmailField(required=False, label=_('Email'))

    class Meta:
        """Choose the editable fields for user records."""

        model = User
        fields = ['username', 'email', 'password1', 'password2']


class ProjectForm(forms.ModelForm):
    """Edit project fields for the current project."""

    class Meta:
        """Choose the editable fields for project records."""

        model = Project
        fields = ['name', 'description']
        widgets = {'description': forms.Textarea(attrs={'rows': 4})}
        labels = {'name': _('Name'), 'description': _('Description')}


class ProjectSettingsForm(forms.ModelForm):
    """Edit project settings fields for the current project."""

    class Meta:
        """Choose the editable fields for project records."""

        model = Project
        fields = ['name', 'description']
        widgets = {'description': forms.Textarea(attrs={'rows': 4})}
        labels = {'name': _('Name'), 'description': _('Description')}


class ProjectImportCreateForm(forms.Form):
    """Validate a new project's name and the file used to populate it."""

    name = forms.CharField(
        max_length=200,
        label=_('Project name'),
        help_text=_('Leave empty to reuse the project name found in the imported payload.'),
        required=False,
    )
    description = forms.CharField(
        required=False,
        label=_('Description override'),
        widget=forms.Textarea(attrs={'rows': 3}),
    )
    file = forms.FileField(
        label=_('File'),
        help_text=_(
            'BORIS project JSON, PyBehaviorLog reproducibility bundle ZIP, or bundle JSON.'
        ),
    )
    import_sessions = forms.BooleanField(
        required=False,
        initial=True,
        label=_('Import observation sessions'),
    )
    create_live_sessions = forms.BooleanField(
        required=False,
        initial=True,
        label=_('Create live sessions when media files are not available'),
    )


class ProjectCloneForm(forms.Form):
    """Select the name and resources to copy to a new project."""

    name = forms.CharField(max_length=200, label=_('Cloned project name'))
    description = forms.CharField(
        required=False,
        label=_('Description'),
        widget=forms.Textarea(attrs={'rows': 3}),
    )
    include_sessions = forms.BooleanField(
        required=False,
        initial=True,
        label=_('Clone sessions, events, annotations, and variable values'),
    )
    include_videos = forms.BooleanField(
        required=False,
        initial=True,
        label=_('Clone video asset metadata and links'),
    )


class ProjectMembershipForm(forms.ModelForm):
    """Edit project membership fields for the current project."""

    class Meta:
        """Choose the editable fields for project membership records."""

        model = ProjectMembership
        fields = ['user', 'role']
        labels = {'user': _('User'), 'role': _('Role')}

    def __init__(self, *args, project=None, **kwargs):
        self.project = project
        super().__init__(*args, **kwargs)
        queryset = User.objects.order_by('username')
        if project is not None:
            excluded_ids = set(project.memberships.values_list('user_id', flat=True))
            if self.instance and self.instance.pk and self.instance.user_id:
                excluded_ids.discard(self.instance.user_id)
            queryset = queryset.exclude(pk=project.owner_id).exclude(pk__in=excluded_ids)
        self.fields['user'].queryset = queryset


class KeyboardProfileForm(forms.ModelForm):
    """Edit keyboard profile fields for the current project."""

    class Meta:
        """Choose the editable fields for keyboard profile records."""

        model = KeyboardProfile
        fields = ['name', 'description', 'is_default']
        widgets = {'description': forms.Textarea(attrs={'rows': 3})}
        labels = {
            'name': _('Name'),
            'description': _('Description'),
            'is_default': _('Set as default profile'),
        }


class EthogramImportForm(forms.Form):
    """Select an ethogram file and its replacement policy."""

    file = forms.FileField(
        label=_('File'),
        help_text=_(
            'JSON export from PyBehaviorLog, BORIS-compatible JSON, or native .boris JSON.'
        ),
    )
    replace_existing = forms.BooleanField(
        required=False,
        label=_('Replace all existing ethogram entities'),
        help_text=_('Blocked when the project already contains sessions or events.'),
    )


class ProjectBORISImportForm(forms.Form):
    """Choose a BORIS file and which observations to import."""

    file = forms.FileField(
        label=_('File'),
        help_text=_(
            'BORIS project JSON or PyBehaviorLog reproducibility bundle ZIP/JSON. Sessions and '
            'project entities can be merged into the current project.'
        ),
    )
    import_sessions = forms.BooleanField(
        required=False,
        initial=True,
        label=_('Import observation sessions'),
    )
    create_live_sessions = forms.BooleanField(
        required=False,
        initial=True,
        label=_('Create live sessions when referenced media files are not available'),
        help_text=_(
            'Imported BORIS observations keep their media titles in the notes even when no media '
            'file can be attached automatically.'
        ),
    )


class SessionImportForm(forms.Form):
    """Select an observation file and its import options."""

    file = forms.FileField(
        label=_('File'),
        help_text=_(
            'PyBehaviorLog JSON, BORIS observation/native .boris JSON, BORIS spreadsheet-like '
            'session tables, or CowLog plain-text coding results.'
        ),
    )
    clear_existing = forms.BooleanField(
        required=False,
        label=_('Delete existing events and annotations before import'),
    )


class BehaviorCategoryForm(forms.ModelForm):
    """Edit behavior category fields for the current project."""

    class Meta:
        """Choose the editable fields for behavior category records."""

        model = BehaviorCategory
        fields = ['name', 'color', 'sort_order']
        widgets = {'color': forms.TextInput(attrs={'type': 'color'})}
        labels = {'name': _('Name'), 'color': _('Color'), 'sort_order': SORT_ORDER_LABEL}


class ModifierForm(forms.ModelForm):
    """Edit modifier fields for the current project."""

    class Meta:
        """Choose the editable fields for modifier records."""

        model = Modifier
        fields = ['name', 'description', 'key_binding', 'sort_order']
        widgets = {
            'description': forms.TextInput(),
            'key_binding': forms.TextInput(attrs={'maxlength': 1}),
        }
        labels = {
            'name': _('Name'),
            'description': _('Description'),
            'key_binding': KEY_BINDING_LABEL,
            'sort_order': SORT_ORDER_LABEL,
        }

    def clean_key_binding(self):
        """Normalize the submitted keyboard shortcut to uppercase."""
        return self.cleaned_data['key_binding'].upper()


class SubjectGroupForm(forms.ModelForm):
    """Edit subject group fields for the current project."""

    class Meta:
        """Choose the editable fields for subject group records."""

        model = SubjectGroup
        fields = ['name', 'description', 'color', 'sort_order']
        widgets = {
            'description': forms.TextInput(),
            'color': forms.TextInput(attrs={'type': 'color'}),
        }
        labels = {
            'name': _('Name'),
            'description': _('Description'),
            'color': _('Color'),
            'sort_order': SORT_ORDER_LABEL,
        }


class SubjectForm(forms.ModelForm):
    """Edit subject fields for the current project."""

    class Meta:
        """Choose the editable fields for subject records."""

        model = Subject
        fields = ['name', 'description', 'groups', 'key_binding', 'color', 'sort_order']
        widgets = {
            'description': forms.TextInput(),
            'key_binding': forms.TextInput(attrs={'maxlength': 1}),
            'color': forms.TextInput(attrs={'type': 'color'}),
            'groups': forms.CheckboxSelectMultiple(),
        }
        labels = {
            'name': _('Name'),
            'description': _('Description'),
            'groups': _('Groups'),
            'key_binding': KEY_BINDING_LABEL,
            'color': _('Color'),
            'sort_order': SORT_ORDER_LABEL,
        }

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['groups'].required = False
        self.fields['groups'].widget = forms.CheckboxSelectMultiple()
        if project is not None:
            self.fields['groups'].queryset = project.subject_groups.order_by('sort_order', 'name')

    def clean_key_binding(self):
        """Normalize the submitted keyboard shortcut to uppercase."""
        return (self.cleaned_data.get('key_binding') or '').upper()


class IndependentVariableDefinitionForm(forms.ModelForm):
    """Edit independent variable definition fields for the current project."""

    class Meta:
        """Choose the editable fields for independent variable definition records."""

        model = IndependentVariableDefinition
        fields = ['label', 'description', 'value_type', 'set_values', 'default_value', 'sort_order']
        widgets = {
            'description': forms.TextInput(),
            'set_values': forms.Textarea(attrs={'rows': 3}),
            'default_value': forms.TextInput(),
        }
        labels = {
            'label': _('Label'),
            'description': _('Description'),
            'value_type': _('Value type'),
            'set_values': _('Allowed values'),
            'default_value': _('Default value'),
            'sort_order': SORT_ORDER_LABEL,
        }


class BehaviorForm(forms.ModelForm):
    """Edit behavior fields for the current project."""

    class Meta:
        """Choose the editable fields for behavior records."""

        model = Behavior
        fields = ['category', 'name', 'description', 'key_binding', 'color', 'mode', 'sort_order']
        widgets = {
            'description': forms.TextInput(),
            'key_binding': forms.TextInput(attrs={'maxlength': 1}),
            'color': forms.TextInput(attrs={'type': 'color'}),
        }
        labels = {
            'category': _('Category'),
            'name': _('Name'),
            'description': _('Description'),
            'key_binding': KEY_BINDING_LABEL,
            'color': _('Color'),
            'mode': _('Mode'),
            'sort_order': SORT_ORDER_LABEL,
        }

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['category'].required = False
        if project is not None:
            self.fields['category'].queryset = project.categories.all()

    def clean_key_binding(self):
        """Normalize the submitted keyboard shortcut to uppercase."""
        return self.cleaned_data['key_binding'].upper()


class ObservationTemplateForm(forms.ModelForm):
    """Edit observation template fields for the current project."""

    class Meta:
        """Choose the editable fields for observation template records."""

        model = ObservationTemplate
        fields = [
            'name',
            'description',
            'default_session_kind',
            'behaviors',
            'modifiers',
            'subjects',
            'variable_definitions',
        ]
        widgets = {
            'description': forms.Textarea(attrs={'rows': 3}),
            'behaviors': forms.CheckboxSelectMultiple(),
            'modifiers': forms.CheckboxSelectMultiple(),
            'subjects': forms.CheckboxSelectMultiple(),
            'variable_definitions': forms.CheckboxSelectMultiple(),
        }
        labels = {
            'name': _('Name'),
            'description': _('Description'),
            'default_session_kind': _('Default session kind'),
            'behaviors': _('Behaviors'),
            'modifiers': _('Modifiers'),
            'subjects': _('Subjects'),
            'variable_definitions': _('Independent variables'),
        }

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name in ['behaviors', 'modifiers', 'subjects', 'variable_definitions']:
            self.fields[field_name].required = False
            self.fields[field_name].widget = forms.CheckboxSelectMultiple()
        if project is not None:
            self.fields['behaviors'].queryset = project.behaviors.order_by('sort_order', 'name')
            self.fields['modifiers'].queryset = project.modifiers.order_by('sort_order', 'name')
            self.fields['subjects'].queryset = project.subjects.order_by('sort_order', 'name')
            self.fields['variable_definitions'].queryset = project.variable_definitions.order_by(
                'sort_order', 'label'
            )


class VideoAssetForm(forms.ModelForm):
    """Edit video asset fields for the current project."""

    class Meta:
        """Choose the editable fields for video asset records."""

        model = VideoAsset
        fields = ['title', 'file', 'notes']
        widgets = {'notes': forms.Textarea(attrs={'rows': 4})}
        labels = {'title': _('Title'), 'file': _('File'), 'notes': _('Notes')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields['file'].required = False


class ObservationSegmentForm(forms.ModelForm):
    """Edit observation segment fields for the current project."""

    class Meta:
        """Choose the editable fields for observation segment records."""

        model = ObservationSegment
        fields = [
            'title',
            'start_seconds',
            'end_seconds',
            'status',
            'assignee',
            'reviewer',
            'notes',
        ]
        widgets = {'notes': forms.Textarea(attrs={'rows': 3})}
        labels = {
            'title': _('Title'),
            'start_seconds': _('Start (seconds)'),
            'end_seconds': _('End (seconds)'),
            'status': _('Status'),
            'assignee': _('Assignee'),
            'reviewer': _('Reviewer'),
            'notes': _('Notes'),
        }

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        queryset = User.objects.order_by('username')
        if project is not None:
            member_ids = list(project.memberships.values_list('user_id', flat=True)) + [
                project.owner_id
            ]
            queryset = queryset.filter(pk__in=member_ids).distinct()
        self.fields['assignee'].queryset = queryset
        self.fields['reviewer'].queryset = queryset

    def clean(self):
        """Validate the segment end against its start time."""
        cleaned = super().clean()
        start = cleaned.get('start_seconds')
        end = cleaned.get('end_seconds')
        if start is not None and end is not None and end < start:
            self.add_error(
                'end_seconds', _('End time must be greater than or equal to start time.')
            )
        return cleaned


class ObservationSessionForm(forms.ModelForm):
    """Edit observation session fields for the current project."""

    additional_videos = forms.ModelMultipleChoiceField(
        queryset=VideoAsset.objects.none(),
        required=False,
        label=_('Additional synchronized videos'),
        help_text=_('Additional videos synchronized with the primary one.'),
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        """Choose the editable fields for observation session records."""

        model = ObservationSession
        fields = [
            'template',
            'keyboard_profile',
            'session_kind',
            'video',
            'additional_videos',
            'title',
            'description',
            'playback_rate',
            'frame_step_seconds',
            'recorded_at',
            'notes',
            'review_notes',
        ]
        widgets = {
            'notes': forms.Textarea(attrs={'rows': 4}),
            'description': forms.Textarea(attrs={'rows': 3}),
            'review_notes': forms.Textarea(attrs={'rows': 3}),
            'recorded_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}),
        }
        labels = {
            'template': _('Observation template'),
            'keyboard_profile': _('Keyboard profile'),
            'session_kind': _('Session kind'),
            'video': _('Primary video'),
            'title': _('Title'),
            'description': _('Description'),
            'playback_rate': _('Playback rate'),
            'frame_step_seconds': _('Frame step (seconds)'),
            'recorded_at': _('Recorded at'),
            'notes': _('Notes'),
            'review_notes': _('Review notes'),
        }

    def _variable_help_text(self, definition: IndependentVariableDefinition) -> str:
        help_text = definition.description or ''
        if (
            definition.value_type == IndependentVariableDefinition.TYPE_SET
            and definition.set_values
        ):
            allowed_values = _('Allowed values: %(values)s') % {'values': definition.set_values}
            return f'{help_text} {allowed_values}' if help_text else allowed_values
        return help_text

    def _variable_field(self, definition: IndependentVariableDefinition) -> forms.Field:
        field_options = {'required': False, 'label': definition.label}
        if definition.value_type == IndependentVariableDefinition.TYPE_NUMERIC:
            field = forms.DecimalField(**field_options)
        elif definition.value_type == IndependentVariableDefinition.TYPE_SET:
            choices = [('', _('---------'))] + [(item, item) for item in definition.value_options]
            field = forms.ChoiceField(**field_options, choices=choices)
        elif definition.value_type == IndependentVariableDefinition.TYPE_BOOLEAN:
            field = forms.TypedChoiceField(
                **field_options,
                choices=[('', _('---------')), ('true', _('True')), ('false', _('False'))],
                coerce=str,
            )
        elif definition.value_type == IndependentVariableDefinition.TYPE_TIMESTAMP:
            field = forms.DateTimeField(
                **field_options,
                widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}),
            )
        elif definition.value_type == IndependentVariableDefinition.TYPE_LONGTEXT:
            field = forms.CharField(
                **field_options,
                widget=forms.Textarea(attrs={'rows': 3}),
            )
        else:
            field = forms.CharField(**field_options)
        field.help_text = self._variable_help_text(definition)
        return field

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.project = project
        self.variable_definitions = []
        if project is not None:
            video_qs = project.videos.order_by('title')
            template_qs = project.observation_templates.order_by('name')
            self.fields['video'].queryset = video_qs
            self.fields['additional_videos'].queryset = video_qs
            self.fields['template'].queryset = template_qs
            self.fields['keyboard_profile'].queryset = project.keyboard_profiles.order_by('name')
            self.variable_definitions = list(
                project.variable_definitions.order_by('sort_order', 'label')
            )
            for definition in self.variable_definitions:
                field_name = f'var_{definition.pk}'
                self.fields[field_name] = self._variable_field(definition)
                initial_value = definition.default_value
                if self.instance and self.instance.pk:
                    existing = self.instance.variable_values.filter(definition=definition).first()
                    if existing:
                        initial_value = existing.value
                self.fields[field_name].initial = initial_value
        if self.instance and self.instance.pk:
            linked_ids = list(
                self.instance.video_links.exclude(video=self.instance.video).values_list(
                    'video_id', flat=True
                )
            )
            self.fields['additional_videos'].initial = linked_ids
            if self.instance.recorded_at:
                self.initial['recorded_at'] = self.instance.recorded_at.strftime('%Y-%m-%dT%H:%M')

    def clean(self):
        """Validate the title and media requirements for the selected session type."""
        cleaned_data = super().clean()
        session_kind = cleaned_data.get('session_kind')
        video = cleaned_data.get('video')
        if session_kind == ObservationSession.KIND_MEDIA and video is None:
            self.add_error('video', _('A primary video is required for a media session.'))
        if session_kind == ObservationSession.KIND_MEDIA and not cleaned_data.get('title'):
            self.add_error('title', _('A title is required for a media observation session.'))
        if session_kind == ObservationSession.KIND_LIVE and not cleaned_data.get('title'):
            self.add_error('title', _('A title is required for a live observation session.'))
        if session_kind == ObservationSession.KIND_LIVE:
            cleaned_data['video'] = None
            cleaned_data['additional_videos'] = []
        return cleaned_data

    def save_variable_values(self, session):
        """Persist cleaned independent variable values for the observation."""
        if not self.project:
            return
        for definition in self.variable_definitions:
            field_name = f'var_{definition.pk}'
            value = self.cleaned_data.get(field_name, '')
            if value is None:
                value = ''
            if hasattr(value, 'isoformat'):
                value = value.isoformat()
            ObservationVariableValue.objects.update_or_create(
                session=session,
                definition=definition,
                defaults={'value': str(value)},
            )


class DeleteConfirmForm(forms.Form):
    """Require explicit confirmation of a deletion."""

    confirm = forms.BooleanField(label=_('I confirm the deletion'))
