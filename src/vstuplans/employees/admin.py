from django.contrib import admin

from .models import DepartmentAccountProfile, Employee, EmployeeRemovalVote


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'account', 'last_used_at', 'deleted_at', 'created_at')
    list_filter = ('deleted_at',)
    search_fields = ('full_name', 'name_key', 'account__username')
    readonly_fields = ('created_at', 'name_key')
    actions = ('restore_employees',)

    def restore_employees(self, request, queryset):
        from django.utils import timezone

        updated = queryset.update(deleted_at=None)
        for employee in queryset:
            employee.removal_votes.all().delete()
        self.message_user(request, f'Восстановлено сотрудников: {updated}.')

    restore_employees.short_description = 'Восстановить в списке (снять удаление)'


@admin.register(DepartmentAccountProfile)
class DepartmentAccountProfileAdmin(admin.ModelAdmin):
    list_display = ('account', 'many_employees', 'updated_at')
    list_filter = ('many_employees',)
    search_fields = ('account__username', 'account__first_name', 'account__last_name')
    ordering = ('account__username',)


@admin.register(EmployeeRemovalVote)
class EmployeeRemovalVoteAdmin(admin.ModelAdmin):
    list_display = ('employee', 'voter', 'created_at')
    readonly_fields = ('created_at',)
