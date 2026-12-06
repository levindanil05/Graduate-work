import uuid

from django.conf import settings
from django.db import migrations, models


def seed_rules(apps, schema_editor):
    Rule = apps.get_model('notifications', 'NotificationRule')
    Rule.objects.bulk_create(
        [
            Rule(
                document_type='plx',
                event='transition',
                audiences=['uploader'],
            ),
            Rule(
                document_type='plx',
                event='transition',
                from_status='needs_fix',
                to_status='on_review',
                action='resubmit',
                audiences=['fix_requester', 'participants'],
            ),
            Rule(
                document_type='plx',
                event='transition',
                from_status='new',
                to_status='on_review',
                action='submit',
                audiences=['fix_requester'],
            ),
            Rule(
                document_type='plx',
                event='discussion',
                audiences=['participants'],
            ),
        ]
    )


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('documents', '0008_lifecycle_profiles'),
    ]

    operations = [
        migrations.CreateModel(
            name='NotificationRule',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('document_type', models.CharField(max_length=80, verbose_name='Вид документа')),
                ('event', models.CharField(choices=[('transition', 'Смена статуса'), ('discussion', 'Сообщение в обсуждении')], default='transition', max_length=16, verbose_name='Событие')),
                ('from_status', models.CharField(blank=True, default='', max_length=32, verbose_name='Из статуса')),
                ('to_status', models.CharField(blank=True, default='', max_length=32, verbose_name='В статус')),
                ('action', models.CharField(blank=True, default='', max_length=64, verbose_name='Действие')),
                ('audiences', models.JSONField(blank=True, default=list, verbose_name='Получатели')),
                ('enabled', models.BooleanField(default=True, verbose_name='Включено')),
            ],
            options={
                'verbose_name': 'Правило уведомления',
                'verbose_name_plural': 'Правила уведомлений',
            },
        ),
        migrations.CreateModel(
            name='UserNotification',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('title', models.CharField(max_length=255, verbose_name='Заголовок')),
                ('body', models.TextField(blank=True, default='', verbose_name='Текст')),
                ('link', models.CharField(blank=True, default='', max_length=500, verbose_name='Ссылка')),
                ('idempotency_key', models.CharField(max_length=180, verbose_name='Ключ события')),
                ('read_at', models.DateTimeField(blank=True, null=True, verbose_name='Прочитано')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Создано')),
                ('recipient', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='notifications', to=settings.AUTH_USER_MODEL, verbose_name='Получатель')),
            ],
            options={
                'verbose_name': 'Уведомление',
                'verbose_name_plural': 'Уведомления',
                'ordering': ['-created_at'],
            },
        ),
        migrations.AddConstraint(
            model_name='usernotification',
            constraint=models.UniqueConstraint(fields=('recipient', 'idempotency_key'), name='uniq_notification_recipient_event'),
        ),
        migrations.RunPython(seed_rules, migrations.RunPython.noop),
    ]
