from django.db import migrations, models
import uuid


def seed_profiles(apps, schema_editor):
    from documents.lifecycle import (
        build_plx_lifecycle_profile,
        build_printed_form_lifecycle_profile,
    )

    Profile = apps.get_model('documents', 'DocumentLifecycleProfile')
    Status = apps.get_model('documents', 'DocumentLifecycleStatus')
    Transition = apps.get_model('documents', 'DocumentLifecycleTransition')
    profiles = {
        'plx': build_plx_lifecycle_profile(),
        'printed_form': build_printed_form_lifecycle_profile(),
        'generic': build_plx_lifecycle_profile(),
    }
    for code, profile in profiles.items():
        row = Profile.objects.create(
            document_type=code,
            view_roles=sorted(profile.view_roles),
            create_roles=sorted(profile.create_roles),
            update_roles=sorted(profile.update_roles),
        )
        for position, status in enumerate(profile.statuses):
            Status.objects.create(
                profile=row,
                code=status.code,
                label=status.label,
                position=position,
            )
        for item in profile.transitions:
            Transition.objects.create(
                profile=row,
                action=item.action,
                label=item.label,
                from_status=item.from_status,
                to_status=item.to_status,
                roles=list(item.roles),
                requires_comment=item.requires_comment,
                enabled=True,
            )


def seed_open_fix_requests(apps, schema_editor):
    Version = apps.get_model('documents', 'DocumentVersion')
    Transition = apps.get_model('documents', 'WorkflowTransition')
    FixRequest = apps.get_model('documents', 'FixRequest')
    for version in Version.objects.filter(status='needs_fix'):
        last = (
            Transition.objects.filter(document_version_id=version.id, action='request_fix')
            .order_by('-created_at')
            .first()
        )
        if last is None or not last.actor_id:
            continue
        FixRequest.objects.create(
            id=uuid.uuid4(),
            document_id=version.document_id,
            source_version_id=version.id,
            requester_id=last.actor_id,
            comment=last.action_comment or '',
            status='open',
        )


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0007_companion_relations_and_open_status'),
    ]

    operations = [
        migrations.CreateModel(
            name='DocumentLifecycleProfile',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('document_type', models.CharField(max_length=80, unique=True, verbose_name='Вид документа')),
                ('view_roles', models.JSONField(blank=True, default=list, verbose_name='Кто просматривает')),
                ('create_roles', models.JSONField(blank=True, default=list, verbose_name='Кто создаёт')),
                ('update_roles', models.JSONField(blank=True, default=list, verbose_name='Кто загружает новую редакцию')),
            ],
            options={
                'verbose_name': 'Профиль жизненного цикла',
                'verbose_name_plural': 'Профили жизненного цикла',
            },
        ),
        migrations.CreateModel(
            name='DocumentLifecycleStatus',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(choices=[('new', 'Новый'), ('on_review', 'На проверке'), ('needs_fix', 'Требует доработки'), ('agreed', 'Согласован УО'), ('approved', 'Утверждён'), ('archived', 'В архиве'), ('invalid', 'Некорректный'), ('trashed', 'В корзине')], max_length=32, verbose_name='Код')),
                ('label', models.CharField(max_length=120, verbose_name='Подпись')),
                ('position', models.PositiveIntegerField(default=0, verbose_name='Порядок')),
                ('profile', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='statuses', to='documents.documentlifecycleprofile', verbose_name='Профиль')),
            ],
            options={
                'verbose_name': 'Статус профиля',
                'verbose_name_plural': 'Статусы профиля',
                'ordering': ['position', 'id'],
            },
        ),
        migrations.CreateModel(
            name='DocumentLifecycleTransition',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(max_length=64, verbose_name='Действие')),
                ('label', models.CharField(blank=True, default='', max_length=120, verbose_name='Подпись')),
                ('from_status', models.CharField(max_length=32, verbose_name='Из статуса')),
                ('to_status', models.CharField(max_length=32, verbose_name='В статус')),
                ('roles', models.JSONField(blank=True, default=list, verbose_name='Роли')),
                ('requires_comment', models.BooleanField(default=False, verbose_name='Комментарий обязателен')),
                ('enabled', models.BooleanField(default=True, verbose_name='Включён')),
                ('profile', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='transitions', to='documents.documentlifecycleprofile', verbose_name='Профиль')),
            ],
            options={
                'verbose_name': 'Переход профиля',
                'verbose_name_plural': 'Переходы профиля',
            },
        ),
        migrations.AddConstraint(
            model_name='documentlifecyclestatus',
            constraint=models.UniqueConstraint(fields=('profile', 'code'), name='uniq_lifecycle_status_code'),
        ),
        migrations.AddConstraint(
            model_name='documentlifecycletransition',
            constraint=models.UniqueConstraint(fields=('profile', 'from_status', 'to_status'), name='uniq_lifecycle_transition_pair'),
        ),
        migrations.CreateModel(
            name='FixRequest',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('requester_id', models.IntegerField(verbose_name='Кто отправил на доработку')),
                ('comment', models.TextField(blank=True, default='', verbose_name='Замечание')),
                ('status', models.CharField(choices=[('open', 'Открыт'), ('answered', 'Исправлен'), ('insisted', 'Повторно отправлен без изменений')], default='open', max_length=16, verbose_name='Состояние')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='Создан')),
                ('document', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='fix_requests', to='documents.document')),
                ('response_version', models.ForeignKey(blank=True, null=True, on_delete=models.deletion.SET_NULL, related_name='fix_responses', to='documents.documentversion', verbose_name='Редакция с исправлениями')),
                ('source_version', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='fix_requests', to='documents.documentversion')),
            ],
            options={
                'verbose_name': 'Запрос на доработку',
                'verbose_name_plural': 'Запросы на доработку',
            },
        ),
        migrations.RunPython(seed_profiles, migrations.RunPython.noop),
        migrations.RunPython(seed_open_fix_requests, migrations.RunPython.noop),
    ]
