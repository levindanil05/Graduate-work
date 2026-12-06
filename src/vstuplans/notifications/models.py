import uuid

from django.conf import settings
from django.db import models


class NotificationEvent(models.TextChoices):
    TRANSITION = 'transition', 'Смена статуса'
    DISCUSSION = 'discussion', 'Сообщение в обсуждении'


class Audience(models.TextChoices):
    UPLOADER = 'uploader', 'Загрузивший редакцию'
    FIX_REQUESTER = 'fix_requester', 'Отправивший на доработку'
    REVIEWERS = 'reviewers', 'Проверившие'
    CORRECTION_AUTHOR = 'correction_author', 'Загрузивший исправления'
    PARTICIPANTS = 'participants', 'Участники согласования'


class NotificationRule(models.Model):
    document_type = models.CharField(max_length=80, verbose_name='Вид документа')
    event = models.CharField(
        max_length=16,
        choices=NotificationEvent.choices,
        default=NotificationEvent.TRANSITION,
        verbose_name='Событие',
    )
    from_status = models.CharField(max_length=32, blank=True, default='', verbose_name='Из статуса')
    to_status = models.CharField(max_length=32, blank=True, default='', verbose_name='В статус')
    action = models.CharField(max_length=64, blank=True, default='', verbose_name='Действие')
    audiences = models.JSONField(default=list, blank=True, verbose_name='Получатели')
    enabled = models.BooleanField(default=True, verbose_name='Включено')

    class Meta:
        verbose_name = 'Правило уведомления'
        verbose_name_plural = 'Правила уведомлений'

    def __str__(self) -> str:
        return f'{self.document_type}: {self.event} → {self.to_status or "любой"}'


class UserNotification(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notifications',
        verbose_name='Получатель',
    )
    title = models.CharField(max_length=255, verbose_name='Заголовок')
    body = models.TextField(blank=True, default='', verbose_name='Текст')
    link = models.CharField(max_length=500, blank=True, default='', verbose_name='Ссылка')
    idempotency_key = models.CharField(max_length=180, verbose_name='Ключ события')
    read_at = models.DateTimeField(null=True, blank=True, verbose_name='Прочитано')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создано')

    class Meta:
        verbose_name = 'Уведомление'
        verbose_name_plural = 'Уведомления'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['recipient', 'idempotency_key'],
                name='uniq_notification_recipient_event',
            ),
        ]
