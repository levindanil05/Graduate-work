from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0010_kinds_and_keep_versions'),
        ('employees', '0003_backfill_department_profiles'),
    ]

    operations = [
        migrations.AddField(
            model_name='documentkindslot',
            name='delete_with_parent',
            field=models.BooleanField(default=True, verbose_name='Удалять вместе с главным документом'),
        ),
        migrations.AddField(
            model_name='documentrelation',
            name='trashed_with_primary',
            field=models.BooleanField(default=False, verbose_name='В корзине вместе с главным'),
        ),
        migrations.AddField(
            model_name='documentrelation',
            name='status_before_trash',
            field=models.CharField(blank=True, default='', max_length=32, verbose_name='Статус до корзины'),
        ),
        migrations.AddField(
            model_name='discussionthread',
            name='document',
            field=models.OneToOneField(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='discussion_thread',
                to='documents.document',
                verbose_name='Документ',
            ),
        ),
        migrations.AlterField(
            model_name='discussionthread',
            name='document_version',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='discussion_threads',
                to='documents.documentversion',
                verbose_name='Редакция',
            ),
        ),
        migrations.AddField(
            model_name='discussionmessage',
            name='about_version',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='discussion_messages',
                to='documents.documentversion',
                verbose_name='Редакция',
            ),
        ),
        migrations.AddField(
            model_name='discussionmessage',
            name='is_system',
            field=models.BooleanField(default=False, verbose_name='Служебное'),
        ),
    ]
