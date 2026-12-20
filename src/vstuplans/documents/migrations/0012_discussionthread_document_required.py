# После RunPython в 0011 поле document уже заполнено. Отдельная миграция нужна,
# чтобы PostgreSQL применил ALTER TABLE после commit, а не в той же транзакции,
# где были UPDATE/DELETE (ошибка «pending trigger events»).
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0011_parent_delete_and_document_chat'),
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
