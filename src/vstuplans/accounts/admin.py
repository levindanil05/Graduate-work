from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin as DjangoUserAdmin
from django.contrib.auth.models import Group, User

from accounts.roles import ROLE_DISPLAY_NAMES, Role
from employees.models import DepartmentAccountProfile


# Свободной регистрации нет: учётные записи создаёт только администратор
# (Admin → Пользователи или createsuperuser).

admin.site.unregister(User)
admin.site.unregister(Group)


class DepartmentAccountProfileInline(admin.StackedInline):
    model = DepartmentAccountProfile
    extra = 0
    fields = ('many_employees',)
    verbose_name = 'Профиль учётки подразделения'
    verbose_name_plural = 'Профиль учётки подразделения'


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = DjangoUserAdmin.list_display + ('role_labels', 'many_employees_display')
    filter_horizontal = ('groups', 'user_permissions')
    inlines = (DepartmentAccountProfileInline,)

    @admin.display(description='Несколько сотрудников', boolean=True)
    def many_employees_display(self, obj: User) -> bool:
        try:
            profile = obj.department_profile
        except DepartmentAccountProfile.DoesNotExist:
            return True
        return profile.many_employees

    @admin.display(description='Роли')
    def role_labels(self, obj: User) -> str:
        known = {r.value: ROLE_DISPLAY_NAMES[r] for r in Role}
        labels = [
            known[name]
            for name in obj.groups.values_list('name', flat=True)
            if name in known
        ]
        if obj.is_superuser and ROLE_DISPLAY_NAMES[Role.ADMINISTRATOR] not in labels:
            labels.insert(0, ROLE_DISPLAY_NAMES[Role.ADMINISTRATOR])
        return ', '.join(labels) or '—'


@admin.register(Group)
class RoleGroupAdmin(GroupAdmin):
    """Группы ролей видны в админке; имена групп-ролей не удалять."""

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.name in {r.value for r in Role}:
            return False
        return super().has_delete_permission(request, obj)
