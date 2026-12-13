from django.db import migrations


def backfill_profiles(apps, schema_editor) -> None:
    User = apps.get_model('auth', 'User')
    Profile = apps.get_model('employees', 'DepartmentAccountProfile')
    for user in User.objects.all().iterator():
        Profile.objects.get_or_create(account=user, defaults={'many_employees': True})


def remove_profiles(apps, schema_editor) -> None:
    Profile = apps.get_model('employees', 'DepartmentAccountProfile')
    Profile.objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [
        ('employees', '0002_departmentaccountprofile'),
    ]

    operations = [
        migrations.RunPython(backfill_profiles, reverse_code=remove_profiles),
    ]
