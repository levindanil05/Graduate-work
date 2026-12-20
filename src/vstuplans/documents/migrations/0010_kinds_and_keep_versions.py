from django.db import migrations, models
import django.db.models.deletion


def seed_kinds_and_limits(apps, schema_editor):
    from django.conf import settings

    from documents.document_types import DEFAULT_DOCUMENT_TYPES

    Kind = apps.get_model('documents', 'DocumentKind')
    Slot = apps.get_model('documents', 'DocumentKindSlot')
    Profile = apps.get_model('documents', 'DocumentLifecycleProfile')

    raw = getattr(settings, 'DOCUMENT_TYPES', None) or [dict(item) for item in DEFAULT_DOCUMENT_TYPES]
    for position, item in enumerate(raw):
        kind = Kind.objects.create(
            code=str(item['code']),
            label=str(item['label']),
            label_plural=str(item.get('label_plural') or ''),
            file_extensions=list(item.get('file_extensions') or []),
            naming_strategy=str(item.get('naming_strategy') or 'filename'),
            metadata_extractor=str(item.get('metadata_extractor') or ''),
            position=position,
        )
        for slot in item.get('companions') or ():
            Slot.objects.create(
                parent=kind,
                code=str(slot['code']),
                anchor=str(slot.get('anchor') or 'document'),
                cardinality=str(slot.get('cardinality') or '0..n'),
                generator=str(slot.get('generator') or ''),
            )

    Profile.objects.filter(document_type='printed_form').update(keep_versions=1)
    Profile.objects.exclude(document_type='printed_form').update(keep_versions=0)


def unseed_kinds(apps, schema_editor):
    Kind = apps.get_model('documents', 'DocumentKind')
    Kind.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0009_employee_authorship_and_draft_label'),
    ]

    operations = [
        migrations.AddField(
            model_name='documentlifecycleprofile',
            name='keep_versions',
            field=models.IntegerField(
                default=0,
                help_text='0 или меньше — хранить все редакции. Текущая и утверждённая редакции сохраняются всегда.',
                verbose_name='Сколько редакций хранить',
            ),
        ),
        migrations.CreateModel(
            name='DocumentKind',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=80, unique=True, verbose_name='Код')),
                ('label', models.CharField(max_length=120, verbose_name='Название')),
                ('label_plural', models.CharField(blank=True, default='', max_length=120, verbose_name='Название во множественном числе')),
                ('file_extensions', models.JSONField(blank=True, default=list, verbose_name='Расширения файлов')),
                ('naming_strategy', models.CharField(default='filename', max_length=40, verbose_name='Стратегия имени')),
                ('metadata_extractor', models.CharField(blank=True, default='', max_length=40, verbose_name='Разбор файла')),
                ('position', models.PositiveIntegerField(default=0, verbose_name='Порядок')),
            ],
            options={
                'verbose_name': 'Вид документа',
                'verbose_name_plural': 'Виды документов',
                'ordering': ['position', 'code'],
            },
        ),
        migrations.CreateModel(
            name='DocumentKindSlot',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=80, verbose_name='Вид связанного документа')),
                ('anchor', models.CharField(choices=[('document', 'Весь документ'), ('edition', 'Редакция')], default='document', max_length=16, verbose_name='К чему привязан')),
                ('cardinality', models.CharField(choices=[('0..1', 'Не больше одного'), ('0..n', 'Несколько'), ('1', 'Ровно один')], default='0..n', max_length=8, verbose_name='Сколько можно привязать')),
                ('generator', models.CharField(blank=True, default='', max_length=80, verbose_name='Генератор')),
                ('parent', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='slots', to='documents.documentkind', verbose_name='Главный вид')),
            ],
            options={
                'verbose_name': 'Слот связанного документа',
                'verbose_name_plural': 'Слоты связанных документов',
            },
        ),
        migrations.AddConstraint(
            model_name='documentkindslot',
            constraint=models.UniqueConstraint(fields=('parent', 'code'), name='uniq_document_kind_slot'),
        ),
        migrations.RunPython(seed_kinds_and_limits, unseed_kinds),
    ]
