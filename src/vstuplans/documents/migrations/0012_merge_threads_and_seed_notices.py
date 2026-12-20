from django.db import migrations


def merge_threads_and_seed_notices(apps, schema_editor):
    Thread = apps.get_model('documents', 'DiscussionThread')
    Message = apps.get_model('documents', 'DiscussionMessage')
    Version = apps.get_model('documents', 'DocumentVersion')
    Employee = apps.get_model('employees', 'Employee')
    User = apps.get_model('auth', 'User')

    by_document: dict = {}
    for thread in Thread.objects.exclude(document_id=None).order_by('created_at'):
        by_document.setdefault(thread.document_id, thread)

    for thread in Thread.objects.select_related('document_version').order_by('created_at'):
        if thread.document_id:
            keeper = by_document.get(thread.document_id)
            if keeper is None:
                by_document[thread.document_id] = thread
                continue
            if keeper.id != thread.id:
                Message.objects.filter(thread=thread).update(thread=keeper)
                thread.delete()
            continue

        version = thread.document_version
        if version is None:
            continue
        Message.objects.filter(thread=thread, is_system=False).update(about_version_id=version.id)
        document_id = version.document_id
        keeper = by_document.get(document_id)
        if keeper is None:
            thread.document_id = document_id
            thread.save(update_fields=['document'])
            by_document[document_id] = thread
            continue
        Message.objects.filter(thread=thread).update(thread=keeper)
        thread.delete()

    for version in Version.objects.select_related('created_by_employee').order_by('created_at'):
        thread = by_document.get(version.document_id)
        if thread is None:
            thread = Thread.objects.filter(document_id=version.document_id).order_by('created_at').first()
        if thread is None:
            thread = Thread.objects.create(document_id=version.document_id, document_version_id=version.id)
            by_document[version.document_id] = thread
        elif thread.document_id is None:
            thread.document_id = version.document_id
            thread.save(update_fields=['document'])
            by_document[version.document_id] = thread

        if Message.objects.filter(thread=thread, is_system=True, about_version_id=version.id).exists():
            continue

        name = ''
        if version.created_by_employee_id:
            employee = Employee.objects.filter(pk=version.created_by_employee_id).first()
            if employee is not None:
                name = employee.full_name
        if not name and version.created_by_user_id:
            user = User.objects.filter(pk=version.created_by_user_id).first()
            if user is not None:
                name = f'{user.first_name} {user.last_name}'.strip() or (user.username or '')
        text = (
            f'{name} загрузил редакцию №{version.version_number}'
            if name
            else f'Загружена редакция №{version.version_number}'
        )
        notice = Message.objects.create(
            thread=thread,
            message=text,
            is_system=True,
            about_version_id=version.id,
        )
        Message.objects.filter(pk=notice.pk).update(
            created_at=version.created_at,
            updated_at=version.created_at,
        )

    for message in Message.objects.filter(is_system=False, about_version__isnull=True).select_related('thread'):
        thread = message.thread
        if thread.document_id is None:
            continue
        version = (
            Version.objects.filter(document_id=thread.document_id, created_at__lte=message.created_at)
            .order_by('-created_at', '-version_number')
            .first()
        )
        if version is not None:
            message.about_version_id = version.id
            message.save(update_fields=['about_version'])


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0011_parent_delete_and_document_chat'),
        ('employees', '0003_backfill_department_profiles'),
    ]

    operations = [
        migrations.RunPython(merge_threads_and_seed_notices, noop),
    ]
