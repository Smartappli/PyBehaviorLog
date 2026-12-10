"""Configure Django administration for projects and observations."""

from django.contrib import admin

from .models import (
    Behavior,
    BehaviorCategory,
    IndependentVariableDefinition,
    KeyboardProfile,
    Modifier,
    ObservationAuditLog,
    ObservationEvent,
    ObservationSegment,
    ObservationSession,
    ObservationTemplate,
    ObservationVariableValue,
    Project,
    ProjectMembership,
    SessionAnnotation,
    SessionVideoLink,
    Subject,
    SubjectGroup,
    VideoAsset,
)


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    """List project records by name, owner, created at."""

    list_display = ('name', 'owner', 'created_at')
    search_fields = ('name', 'owner__username')
    filter_horizontal = ('collaborators',)


@admin.register(ProjectMembership)
class ProjectMembershipAdmin(admin.ModelAdmin):
    """List project membership records by project, user, role."""

    list_display = ('project', 'user', 'role', 'created_at')
    list_filter = ('role', 'project')
    search_fields = ('project__name', 'user__username')


@admin.register(KeyboardProfile)
class KeyboardProfileAdmin(admin.ModelAdmin):
    """List keyboard profile records by name, project, is default."""

    list_display = ('name', 'project', 'is_default', 'updated_at')
    list_filter = ('project', 'is_default')
    search_fields = ('name', 'description')


@admin.register(BehaviorCategory)
class BehaviorCategoryAdmin(admin.ModelAdmin):
    """List behavior category records by name, project, sort order."""

    list_display = ('name', 'project', 'sort_order', 'color')
    list_filter = ('project',)
    search_fields = ('name',)


@admin.register(Modifier)
class ModifierAdmin(admin.ModelAdmin):
    """List modifier records by name, project, key binding."""

    list_display = ('name', 'project', 'key_binding', 'sort_order')
    list_filter = ('project',)
    search_fields = ('name', 'description')


@admin.register(SubjectGroup)
class SubjectGroupAdmin(admin.ModelAdmin):
    """List subject group records by name, project, sort order."""

    list_display = ('name', 'project', 'sort_order', 'color')
    list_filter = ('project',)
    search_fields = ('name', 'description')


@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    """List subject records by name, project, key binding."""

    list_display = ('name', 'project', 'key_binding', 'sort_order', 'color')
    list_filter = ('project', 'groups')
    search_fields = ('name', 'description')
    filter_horizontal = ('groups',)


@admin.register(IndependentVariableDefinition)
class IndependentVariableDefinitionAdmin(admin.ModelAdmin):
    """List independent variable definition records by label, project, value type."""

    list_display = ('label', 'project', 'value_type', 'sort_order', 'default_value')
    list_filter = ('project', 'value_type')
    search_fields = ('label', 'description', 'set_values')


@admin.register(Behavior)
class BehaviorAdmin(admin.ModelAdmin):
    """List behavior records by name, project, mode."""

    list_display = ('name', 'project', 'mode', 'key_binding', 'category', 'sort_order')
    list_filter = ('project', 'mode', 'category')
    search_fields = ('name', 'description')


@admin.register(ObservationTemplate)
class ObservationTemplateAdmin(admin.ModelAdmin):
    """List observation template records by name, project, default session kind."""

    list_display = ('name', 'project', 'default_session_kind', 'created_at')
    list_filter = ('project', 'default_session_kind')
    search_fields = ('name', 'description')
    filter_horizontal = ('behaviors', 'modifiers', 'subjects', 'variable_definitions')


@admin.register(VideoAsset)
class VideoAssetAdmin(admin.ModelAdmin):
    """List video asset records by title, project, uploaded at."""

    list_display = ('title', 'project', 'uploaded_at')
    list_filter = ('project',)
    search_fields = ('title', 'notes')


class SessionVideoInline(admin.TabularInline):
    """Edit linked videos on the session administration page."""

    model = SessionVideoLink
    extra = 0


class VariableValueInline(admin.TabularInline):
    """Edit observation variable values on the session administration page."""

    model = ObservationVariableValue
    extra = 0


@admin.register(ObservationSession)
class ObservationSessionAdmin(admin.ModelAdmin):
    """List observation session records by title, project, session kind."""

    list_display = (
        'title',
        'project',
        'session_kind',
        'workflow_status',
        'keyboard_profile',
        'video',
        'observer',
        'playback_rate',
        'frame_step_seconds',
        'created_at',
    )
    list_filter = ('project', 'session_kind', 'workflow_status', 'observer')
    search_fields = ('title', 'notes', 'description', 'review_notes')
    inlines = [SessionVideoInline, VariableValueInline]


@admin.register(ObservationSegment)
class ObservationSegmentAdmin(admin.ModelAdmin):
    """List observation segment records by session, title, start seconds."""

    list_display = (
        'session',
        'title',
        'start_seconds',
        'end_seconds',
        'status',
        'assignee',
        'reviewer',
    )
    list_filter = ('session__project', 'status')
    search_fields = ('session__title', 'title', 'notes', 'assignee__username', 'reviewer__username')


@admin.register(ObservationEvent)
class ObservationEventAdmin(admin.ModelAdmin):
    """List observation event records by session, subject, behavior."""

    list_display = (
        'session',
        'subject',
        'behavior',
        'event_kind',
        'timestamp_seconds',
        'frame_index',
        'created_at',
    )
    list_filter = ('session__project', 'event_kind', 'behavior__mode', 'subject', 'subjects')
    search_fields = ('session__title', 'behavior__name', 'subject__name', 'comment')
    filter_horizontal = ('modifiers', 'subjects')


@admin.register(SessionAnnotation)
class SessionAnnotationAdmin(admin.ModelAdmin):
    """List session annotation records by session, title, timestamp seconds."""

    list_display = ('session', 'title', 'timestamp_seconds', 'created_by', 'created_at')
    list_filter = ('session__project',)
    search_fields = ('session__title', 'title', 'note')


@admin.register(SessionVideoLink)
class SessionVideoLinkAdmin(admin.ModelAdmin):
    """List session video link records by session, video, sort order."""

    list_display = ('session', 'video', 'sort_order')
    list_filter = ('session__project',)


@admin.register(ObservationVariableValue)
class ObservationVariableValueAdmin(admin.ModelAdmin):
    """List observation variable value records by session, definition, value."""

    list_display = ('session', 'definition', 'value')
    list_filter = ('session__project', 'definition')
    search_fields = ('session__title', 'definition__label', 'value')


@admin.register(ObservationAuditLog)
class ObservationAuditLogAdmin(admin.ModelAdmin):
    """List observation audit log records by session, action, target type."""

    list_display = ('session', 'action', 'target_type', 'target_id', 'actor', 'created_at')
    list_filter = ('session__project', 'action', 'target_type')
    search_fields = ('session__title', 'summary', 'actor__username')
