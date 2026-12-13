from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone


class Employee(models.Model):
    """Конкретный сотрудник внутри учётки подразделения.

    Учётка подразделения (``account``) общая на кафедру/отдел; сотрудник —
    персонализация «кто именно работал». Запись никогда не удаляется
    физически: только мягкое удаление (``deleted_at``), история действий
    сохраняется.
    """

    account = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='department_employees',
        verbose_name='Учётка подразделения',
    )
    full_name = models.CharField(max_length=255, verbose_name='ФИО')
    name_key = models.CharField(max_length=255, db_index=True, verbose_name='Ключ ФИО')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    last_used_at = models.DateTimeField(null=True, blank=True, verbose_name='Последний раз выбран')
    deleted_at = models.DateTimeField(null=True, blank=True, verbose_name='Удалён')

    class Meta:
        verbose_name = 'Сотрудник подразделения'
        verbose_name_plural = 'Сотрудники подразделений'
        ordering = ['full_name']
        constraints = [
            models.UniqueConstraint(
                fields=['account', 'name_key'],
                name='uniq_employee_account_name_key',
            ),
        ]

    def __str__(self) -> str:
        return self.full_name

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    @property
    def account_label(self) -> str:
        return self.account.get_full_name() or self.account.username

    def removal_votes_count(self) -> int:
        return self.removal_votes.count()

    def touch(self) -> None:
        self.last_used_at = timezone.now()
        self.save(update_fields=['last_used_at'])


class DepartmentAccountProfile(models.Model):
    """Профиль учётки подразделения: сколько сотрудников внутри неё.

    Учётка называется по роли/подразделению организации, а конкретные
    люди записываются внутри неё сотрудниками (``Employee``). Если
    сотрудников несколько — действует полный сценарий представления
    («Кто вы?», список, голоса за удаление). Если сотрудников один
    («единоличная» учётка) — единственный сотрудник привязывается
    серверно к самой учётке и не зависит от сессии/браузера.
    """

    account = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='department_profile',
        verbose_name='Учётка подразделения',
    )
    many_employees = models.BooleanField(
        default=True,
        verbose_name='Подразделение с несколькими сотрудниками',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Обновлён')

    class Meta:
        verbose_name = 'Профиль учётки подразделения'
        verbose_name_plural = 'Профили учёток подразделений'

    def __str__(self) -> str:
        return f'{self.account} — {"несколько сотрудников" if self.many_employees else "один сотрудник"}'


class EmployeeRemovalVote(models.Model):
    """Голос сотрудника за удаление коллеги из списка подразделения."""

    employee = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name='removal_votes',
        verbose_name='Сотрудник',
    )
    voter = models.ForeignKey(
        Employee,
        on_delete=models.CASCADE,
        related_name='removal_votes_cast',
        verbose_name='Голосовавший',
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Создан')

    class Meta:
        verbose_name = 'Голос за удаление сотрудника'
        verbose_name_plural = 'Голоса за удаление сотрудников'
        ordering = ['created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['employee', 'voter'],
                name='uniq_employee_removal_vote',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.voter} → {self.employee}'
