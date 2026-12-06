from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('external_sync', '0003_agreed_status_edition_and_types'),
    ]

    operations = [
        migrations.AddField(
            model_name='syncrun',
            name='started_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='Начат'),
        ),
        migrations.AddField(
            model_name='syncrun',
            name='origin',
            field=models.CharField(
                blank=True,
                choices=[
                    ('manual_ui', 'Запущен из интерфейса'),
                    ('manual_cli', 'Запущен из консоли'),
                    ('schedule', 'Запущен по расписанию'),
                ],
                default='',
                max_length=16,
                verbose_name='Источник запуска',
            ),
        ),
        migrations.AddField(
            model_name='syncrun',
            name='mode',
            field=models.CharField(blank=True, default='', max_length=16, verbose_name='Режим'),
        ),
        migrations.AddField(
            model_name='syncrun',
            name='connection_slug',
            field=models.CharField(blank=True, default='', max_length=64, verbose_name='Код подключения'),
        ),
        migrations.AddField(
            model_name='syncrun',
            name='connection_name',
            field=models.CharField(blank=True, default='', max_length=255, verbose_name='Название подключения'),
        ),
        migrations.AddField(
            model_name='syncrun',
            name='unchanged_plans_count',
            field=models.PositiveIntegerField(
                blank=True,
                null=True,
                verbose_name='Без изменений, есть в обоих хранилищах',
            ),
        ),
        migrations.AlterField(
            model_name='syncrun',
            name='status',
            field=models.CharField(
                choices=[
                    ('queued', 'В очереди'),
                    ('planning', 'Планирование'),
                    ('applying', 'Применение'),
                    ('completed', 'Завершён'),
                    ('completed_with_errors', 'Завершён с ошибками'),
                    ('paused', 'Приостановлен'),
                    ('failed', 'Ошибка'),
                ],
                default='queued',
                max_length=32,
                verbose_name='Статус',
            ),
        ),
    ]
