from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0012_merge_threads_and_seed_notices'),
    ]

    operations = [
        migrations.AlterField(
            model_name='discussionthread',
            name='document',
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name='discussion_thread',
                to='documents.document',
                verbose_name='Документ',
            ),
        ),
    ]
