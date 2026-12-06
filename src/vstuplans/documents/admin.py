from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError

from accounts.roles import Role
from documents.document_types import list_specs
from documents.entities import WorkflowAction

from .audit import ActionLog
from .models import (
    DiscussionMessage,
    DiscussionThread,
    Document,
    DocumentAlias,
    DocumentLifecycleProfile,
    DocumentLifecycleStatus,
    DocumentLifecycleTransition,
    DocumentRelation,
    DocumentTypeStrategy,
    DocumentVersion,
    FixRequest,
    VersionStatus,
    WorkflowTransition,
)

_ACTION_TARGETS = {
    WorkflowAction.APPROVE.value: VersionStatus.APPROVED,
    WorkflowAction.REQUEST_FIX.value: VersionStatus.NEEDS_FIX,
    WorkflowAction.RESUBMIT.value: VersionStatus.ON_REVIEW,
    WorkflowAction.SUBMIT.value: VersionStatus.ON_REVIEW,
    WorkflowAction.AGREE.value: VersionStatus.AGREED,
    WorkflowAction.ARCHIVE.value: VersionStatus.ARCHIVED,
}
_EDITABLE_ACTIONS = tuple(_ACTION_TARGETS)
_ROLE_CODES = tuple(role.value for role in Role)


class DocumentAdminForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [('', '---------'), *[(spec.code, spec.label) for spec in list_specs()]]
        current = getattr(self.instance, 'document_type', '') or ''
        if current and current not in {code for code, _label in choices}:
            choices.append((current, current))
        self.fields['document_type'].widget = forms.Select(choices=choices)


class DocumentAliasInline(admin.TabularInline):
    model = DocumentAlias
    extra = 0


class DocumentVersionInline(admin.TabularInline):
    model = DocumentVersion
    extra = 0
    fields = (
        'version_number',
        'status',
        'source_filename',
        'storage_key',
        'content_hash',
        'updated_at',
    )
    readonly_fields = ('updated_at',)
    show_change_link = True


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    form = DocumentAdminForm
    list_display = ('canonical_name', 'document_type', 'current_version', 'updated_at')
    list_filter = ('document_type',)
    search_fields = ('canonical_name', 'aliases__alias')
    inlines = (DocumentAliasInline, DocumentVersionInline)


@admin.register(DocumentVersion)
class DocumentVersionAdmin(admin.ModelAdmin):
    list_display = (
        'source_filename',
        'document',
        'version_number',
        'status',
        'storage_key',
        'updated_at',
    )
    list_filter = ('status',)
    search_fields = ('source_filename', 'storage_key', 'document__canonical_name')


admin.site.register(DiscussionThread)
admin.site.register(DiscussionMessage)
admin.site.register(WorkflowTransition)
class DocumentLifecycleStatusInline(admin.TabularInline):
    model = DocumentLifecycleStatus
    extra = 0


class DocumentLifecycleTransitionForm(forms.ModelForm):
    class Meta:
        model = DocumentLifecycleTransition
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['action'].widget = forms.Select(choices=[('', '---------'), *((code, code) for code in _EDITABLE_ACTIONS)])
        status_choices = [('', '---------'), *VersionStatus.choices]
        self.fields['from_status'].widget = forms.Select(choices=status_choices)
        self.fields['to_status'].widget = forms.Select(choices=status_choices)

    def clean(self):
        cleaned = super().clean()
        action = cleaned.get('action')
        target = cleaned.get('to_status')
        expected = _ACTION_TARGETS.get(action)
        if expected and target and target != expected:
            raise ValidationError('Это действие нельзя направить в выбранный статус.')
        if action in {
            WorkflowAction.MOVE_TO_TRASH.value,
            WorkflowAction.RESTORE.value,
            WorkflowAction.HARD_DELETE.value,
            WorkflowAction.MARK_INVALID.value,
        }:
            raise ValidationError('Корзина, восстановление и удаление настраиваются системой.')
        roles = cleaned.get('roles') or []
        unknown = [role for role in roles if role not in _ROLE_CODES]
        if unknown:
            raise ValidationError(f'Неизвестные роли: {", ".join(unknown)}')
        return cleaned


class DocumentLifecycleTransitionInline(admin.TabularInline):
    model = DocumentLifecycleTransition
    form = DocumentLifecycleTransitionForm
    extra = 0


@admin.register(DocumentLifecycleProfile)
class DocumentLifecycleProfileAdmin(admin.ModelAdmin):
    list_display = ('document_type',)
    inlines = (DocumentLifecycleStatusInline, DocumentLifecycleTransitionInline)


admin.site.register(DocumentTypeStrategy)
admin.site.register(FixRequest)


@admin.register(DocumentRelation)
class DocumentRelationAdmin(admin.ModelAdmin):
    list_display = (
        'slot_code',
        'source_document',
        'target_document',
        'target_version',
        'is_current',
        'updated_at',
    )
    list_filter = ('slot_code', 'is_current')
    search_fields = (
        'source_document__canonical_name',
        'target_document__canonical_name',
    )


@admin.register(ActionLog)
class ActionLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'action', 'actor', 'object_type', 'object_id')
    list_filter = ('action', 'object_type')
    search_fields = ('object_id', 'action', 'metadata')
    readonly_fields = ('created_at',)
