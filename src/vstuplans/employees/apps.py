from django.apps import AppConfig
from django.db.models.signals import post_save


class EmployeesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'employees'
    verbose_name = 'Сотрудники подразделений'

    def ready(self) -> None:
        from django.contrib.auth import get_user_model

        from .models import DepartmentAccountProfile

        def _create_department_profile(sender, instance, created, **kwargs) -> None:
            if created:
                DepartmentAccountProfile.objects.get_or_create(
                    account=instance, defaults={'many_employees': True}
                )

        post_save.connect(
            _create_department_profile,
            sender=get_user_model(),
            dispatch_uid='employees_create_department_profile',
        )
