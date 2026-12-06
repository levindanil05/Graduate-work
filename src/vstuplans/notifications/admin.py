from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError

from documents.lifecycle import get_lifecycle_profile

from .models import Audience, NotificationRule, UserNotification

_AUDIENCES = {item.value for item in Audience}


class NotificationRuleForm(forms.ModelForm):
    class Meta:
        model = NotificationRule
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()
        audiences = cleaned.get('audiences') or []
        unknown = [item for item in audiences if item not in _AUDIENCES]
        if unknown:
            raise ValidationError(f'Неизвестные получатели: {", ".join(unknown)}')
        document_type = cleaned.get('document_type')
        if document_type and (cleaned.get('from_status') or cleaned.get('to_status') or cleaned.get('action')):
            profile = get_lifecycle_profile(document_type)
            live = any(
                (not cleaned.get('from_status') or item.from_status == cleaned.get('from_status'))
                and (not cleaned.get('to_status') or item.to_status == cleaned.get('to_status'))
                and (not cleaned.get('action') or item.action == cleaned.get('action'))
                for item in profile.transitions
            )
            if not live:
                raise ValidationError('В действующем профиле нет такого перехода.')
        return cleaned


@admin.register(NotificationRule)
class NotificationRuleAdmin(admin.ModelAdmin):
    form = NotificationRuleForm
    list_display = ('document_type', 'event', 'from_status', 'to_status', 'action', 'enabled')
    list_filter = ('document_type', 'event', 'enabled')


@admin.register(UserNotification)
class UserNotificationAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'recipient', 'title', 'read_at')
    search_fields = ('title', 'recipient__username')
    readonly_fields = ('created_at',)
