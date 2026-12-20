from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.html import format_html

from accounts.roles import ROLE_DISPLAY_NAMES, Role
from documents.document_types import list_specs
from documents.entities import WorkflowAction
from documents.lifecycle import ensure_lifecycle_profile, keep_versions_for
from documents.workflow_ui import action_label

from .audit import ActionLog
from .models import (
    DiscussionMessage,
    DiscussionThread,
    Document,
    DocumentAlias,
    DocumentKind,
    DocumentKindSlot,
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

_ROLE_CHOICES = [(role.value, ROLE_DISPLAY_NAMES[role]) for role in Role]
_NAMING_CHOICES = (('filename', 'По имени файла'), ('plx', 'Учебный план (PLX)'))
_EXTRACTOR_CHOICES = (('', 'Без разбора файла'), ('plx', 'Учебный план (PLX)'))

_ACTION_TARGETS = {
    WorkflowAction.APPROVE.value: VersionStatus.APPROVED,
    WorkflowAction.REQUEST_FIX.value: VersionStatus.NEEDS_FIX,
    WorkflowAction.RESUBMIT.value: VersionStatus.ON_REVIEW,
    WorkflowAction.SUBMIT.value: VersionStatus.ON_REVIEW,
    WorkflowAction.AGREE.value: VersionStatus.AGREED,
    WorkflowAction.ARCHIVE.value: VersionStatus.ARCHIVED,
}
_EDITABLE_ACTIONS = tuple(_ACTION_TARGETS)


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


class DocumentLifecycleProfileForm(forms.ModelForm):
    view_roles = forms.MultipleChoiceField(
        label='Кто просматривает',
        choices=_ROLE_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )
    create_roles = forms.MultipleChoiceField(
        label='Кто создаёт',
        choices=_ROLE_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )
    update_roles = forms.MultipleChoiceField(
        label='Кто загружает новую редакцию',
        choices=_ROLE_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )

    class Meta:
        model = DocumentLifecycleProfile
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields['view_roles'].initial = self.instance.view_roles or []
            self.fields['create_roles'].initial = self.instance.create_roles or []
            self.fields['update_roles'].initial = self.instance.update_roles or []

    def clean_view_roles(self):
        return list(self.cleaned_data.get('view_roles') or [])

    def clean_create_roles(self):
        return list(self.cleaned_data.get('create_roles') or [])

    def clean_update_roles(self):
        return list(self.cleaned_data.get('update_roles') or [])


class DocumentLifecycleTransitionForm(forms.ModelForm):
    roles = forms.MultipleChoiceField(
        label='Роли',
        choices=_ROLE_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )

    class Meta:
        model = DocumentLifecycleTransition
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['action'].widget = forms.Select(
            choices=[('', '---------'), *((code, action_label(code)) for code in _EDITABLE_ACTIONS)]
        )
        status_choices = [('', '---------'), *VersionStatus.choices]
        self.fields['from_status'].widget = forms.Select(choices=status_choices)
        self.fields['to_status'].widget = forms.Select(choices=status_choices)
        if self.instance and self.instance.pk:
            self.fields['roles'].initial = self.instance.roles or []

    def clean_roles(self):
        return list(self.cleaned_data.get('roles') or [])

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
        return cleaned


class DocumentLifecycleTransitionInline(admin.TabularInline):
    model = DocumentLifecycleTransition
    form = DocumentLifecycleTransitionForm
    extra = 0


@admin.register(DocumentLifecycleProfile)
class DocumentLifecycleProfileAdmin(admin.ModelAdmin):
    form = DocumentLifecycleProfileForm
    list_display = ('document_type', 'keep_versions')
    inlines = (DocumentLifecycleStatusInline, DocumentLifecycleTransitionInline)


class DocumentKindSlotInline(admin.TabularInline):
    model = DocumentKindSlot
    extra = 0
    fields = ('code', 'anchor', 'cardinality', 'delete_with_parent')


class DocumentKindForm(forms.ModelForm):
    extensions_text = forms.CharField(
        label='Расширения файлов',
        required=False,
        help_text='Через запятую, например .pdf, .xlsx. Пусто — любое расширение.',
    )
    keep_versions = forms.IntegerField(
        label='Сколько редакций хранить',
        initial=0,
        help_text='0 или меньше — хранить все редакции. Текущая и утверждённая сохраняются всегда.',
    )
    naming_strategy = forms.ChoiceField(label='Стратегия имени', choices=_NAMING_CHOICES)
    metadata_extractor = forms.ChoiceField(
        label='Разбор файла',
        choices=_EXTRACTOR_CHOICES,
        required=False,
    )

    class Meta:
        model = DocumentKind
        fields = ('code', 'label', 'label_plural', 'naming_strategy', 'metadata_extractor', 'position')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields['extensions_text'].initial = ', '.join(self.instance.file_extensions or [])
            self.fields['keep_versions'].initial = keep_versions_for(self.instance.code)
            self.fields['code'].disabled = True

    def clean_extensions_text(self):
        raw = self.cleaned_data.get('extensions_text') or ''
        items = []
        for part in raw.split(','):
            item = part.strip().lower()
            if not item:
                continue
            if not item.startswith('.'):
                item = f'.{item}'
            items.append(item)
        return items

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.file_extensions = self.cleaned_data.get('extensions_text') or []
        if commit:
            instance.save()
            self.save_m2m()
        return instance


@admin.register(DocumentKind)
class DocumentKindAdmin(admin.ModelAdmin):
    form = DocumentKindForm
    list_display = ('label', 'code', 'extensions_display', 'keep_versions_display', 'lifecycle_link')
    inlines = (DocumentKindSlotInline,)
    readonly_fields = ('lifecycle_link',)

    def get_fields(self, request, obj=None):
        fields = ['code', 'label', 'label_plural', 'extensions_text', 'naming_strategy', 'metadata_extractor', 'keep_versions', 'position']
        if obj is not None:
            fields.append('lifecycle_link')
        return fields

    @admin.display(description='Расширения')
    def extensions_display(self, obj: DocumentKind) -> str:
        return ', '.join(obj.file_extensions or []) or 'любое'

    @admin.display(description='Сколько редакций хранить')
    def keep_versions_display(self, obj: DocumentKind) -> str:
        value = keep_versions_for(obj.code)
        if value <= 0:
            return 'все'
        return str(value)

    @admin.display(description='Жизненный цикл')
    def lifecycle_link(self, obj: DocumentKind) -> str:
        if not obj or not obj.pk:
            return '—'
        profile = DocumentLifecycleProfile.objects.filter(document_type=obj.code).first()
        if profile is None:
            return 'Профиль появится после сохранения'
        url = reverse('admin:documents_documentlifecycleprofile_change', args=[profile.pk])
        return format_html('<a href="{}">Открыть профиль жизненного цикла</a>', url)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        profile = ensure_lifecycle_profile(obj.code)
        profile.keep_versions = form.cleaned_data.get('keep_versions', 0)
        profile.save(update_fields=['keep_versions'])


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
