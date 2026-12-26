"""Логика сотрудников подразделения: представление, недавние, голоса."""
from __future__ import annotations

import json

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import DepartmentAccountProfile, Employee, EmployeeRemovalVote

SESSION_EMPLOYEE_ID = 'employee_id'
RECENT_COOKIE = 'recent_employee_ids'
RECENT_COOKIE_MAX_AGE = 60 * 60 * 24 * 365
RECENT_LIMIT = 10
FULL_NAME_PLACEHOLDER = 'Феоктистов Владилен Никонорович'


def clean_full_name(value: str) -> str:
    return ' '.join((value or '').split()).strip()


def name_key_for(full_name: str) -> str:
    return clean_full_name(full_name).casefold()


def removal_vote_threshold() -> int:
    try:
        return max(1, int(getattr(settings, 'EMPLOYEE_REMOVAL_VOTES', 2)))
    except (TypeError, ValueError):
        return 2


def active_employees(account) -> list[Employee]:
    return list(
        Employee.objects.filter(account=account, deleted_at__isnull=True).order_by('full_name')
    )


def department_profile(account) -> DepartmentAccountProfile | None:
    if account is None:
        return None
    return DepartmentAccountProfile.objects.filter(account=account).first()


def is_multi_employee_account(account) -> bool:
    """Учётка с несколькими сотрудниками (признак в профиле учётки).

    Профиля нет — учётка новая или ещё не отмеченная администратором:
    безопасное значение ``True``, работает полный сценарий представления.
    """
    profile = department_profile(account)
    return True if profile is None else profile.many_employees


def sole_employee(account) -> Employee | None:
    """Единственный сотрудник единоличной учётки (привязка серверная, без сессии).

    Действует только когда признак снят и активных сотрудников ровно один.
    Если активных больше одного (признак снят ошибочно) — ``None``: вызывающий
    откатывается к обычному сессионному выбору, люди не прячутся.
    """
    if account is None or is_multi_employee_account(account):
        return None
    employees = active_employees(account)
    return employees[0] if len(employees) == 1 else None


def sole_account_applies(account) -> bool:
    """Единоличный режим реально применяется: признак снят и активных не больше одного."""
    if account is None or is_multi_employee_account(account):
        return False
    return len(active_employees(account)) <= 1


def get_employee_by_name(account, full_name: str) -> Employee | None:
    return (
        Employee.objects.filter(account=account, name_key=name_key_for(full_name)).first()
    )


@transaction.atomic
def get_or_create_employee(account, full_name: str) -> Employee:
    """Найти сотрудника по ФИО без учёта регистра или создать нового.

    Совпадение с удалённой записью «подцепляет» её: снимает удаление и
    обнуляет голоса за удаление.
    """
    cleaned = clean_full_name(full_name)
    if not cleaned:
        raise ValueError('Не указано ФИО сотрудника.')
    key = name_key_for(cleaned)
    employee = Employee.objects.filter(account=account, name_key=key).first()
    if employee is not None:
        if employee.is_deleted:
            employee.deleted_at = None
            employee.save(update_fields=['deleted_at'])
            employee.removal_votes.all().delete()
        employee.touch()
        return employee
    employee = Employee.objects.create(
        account=account,
        full_name=cleaned,
        name_key=key,
        last_used_at=timezone.now(),
    )
    return employee


@transaction.atomic
def rename_employee(employee: Employee, new_full_name: str) -> Employee:
    cleaned = clean_full_name(new_full_name)
    if not cleaned:
        raise ValueError('Не указано ФИО сотрудника.')
    key = name_key_for(cleaned)
    clash = (
        Employee.objects.filter(account=employee.account, name_key=key)
        .exclude(pk=employee.pk)
        .first()
    )
    if clash is not None:
        raise ValueError('Человек с таким ФИО уже есть в списке подразделения.')
    employee.full_name = cleaned
    employee.name_key = key
    employee.save(update_fields=['full_name', 'name_key'])
    return employee


@transaction.atomic
def record_removal_vote(employee: Employee, voter: Employee) -> tuple[bool, int]:
    """Засчитать голос; вернуть (удалён, число голосов). Повторный голос того же сотрудника игнорируется."""
    if voter is None or voter.is_deleted:
        raise ValueError('Сначала представьтесь, чтобы голосовать.')
    if employee.is_deleted:
        return True, employee.removal_votes.count()
    EmployeeRemovalVote.objects.get_or_create(employee=employee, voter=voter)
    count = employee.removal_votes.count()
    if count >= removal_vote_threshold():
        employee.deleted_at = timezone.now()
        employee.save(update_fields=['deleted_at'])
        return True, count
    return False, count


@transaction.atomic
def toggle_removal_vote(employee: Employee, voter: Employee) -> tuple[str, int]:
    """Переключить голос: повторный клик снимает мой голос.

    Возвращает (состояние, число голосов): состояние — одно из
    ``'voted'`` (голос засчитан, порог не достигнут), ``'removed'``
    (сотрудник удалён), ``'retracted'`` (мой голос снят),
    ``'revived'`` (мой голос снят, и сотрудник возвращён в список —
    голосов стало меньше порога, чужие голоса сохранены).
    """
    if voter is None or voter.is_deleted:
        raise ValueError('Сначала представьтесь, чтобы голосовать.')
    existing = EmployeeRemovalVote.objects.filter(employee=employee, voter=voter).first()
    if existing is not None:
        existing.delete()
        count = employee.removal_votes.count()
        if employee.is_deleted and count < removal_vote_threshold():
            employee.deleted_at = None
            employee.save(update_fields=['deleted_at'])
            return 'revived', count
        return 'retracted', count
    if employee.is_deleted:
        raise ValueError('Сотрудник уже удалён из списка.')
    EmployeeRemovalVote.objects.create(employee=employee, voter=voter)
    count = employee.removal_votes.count()
    if count >= removal_vote_threshold():
        employee.deleted_at = timezone.now()
        employee.save(update_fields=['deleted_at'])
        return 'removed', count
    return 'voted', count


def current_employee_for_request(request) -> Employee | None:
    employee = getattr(request, 'employee', None)
    if employee is not None:
        return employee
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return None
    # Единоличная учётка: сотрудник привязан к самой учётке в БД и не зависит
    # от сессии/браузера — с другой машины тот же человек подхватывается сам.
    sole = sole_employee(user)
    if sole is not None:
        request.employee = sole
        return sole
    employee_id = request.session.get(SESSION_EMPLOYEE_ID) if hasattr(request, 'session') else None
    if not employee_id:
        return None
    found = (
        Employee.objects.filter(pk=employee_id, account=user, deleted_at__isnull=True).first()
    )
    request.employee = found
    return found


def get_recent_employee_ids(request) -> list[int]:
    raw = ''
    if hasattr(request, 'get_signed_cookie'):
        try:
            raw = request.get_signed_cookie(RECENT_COOKIE, default='') or ''
        except Exception:  # noqa: BLE001 — битая/подделанная cookie игнорируется
            raw = ''
    if not raw and hasattr(request, 'COOKIES'):
        candidate = request.COOKIES.get(RECENT_COOKIE, '')
        # Сырая cookie может быть неподписанным JSON (тесты) — принимаем только JSON.
        if candidate.lstrip().startswith('['):
            raw = candidate
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    ids: list[int] = []
    for item in data:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value not in ids:
            ids.append(value)
    return ids[:RECENT_LIMIT]


def recent_employees(request, limit: int = RECENT_LIMIT) -> list[Employee]:
    """Недавние в этом браузере первыми, затем остальные по последнему выбору."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return []
    by_id = {
        e.pk: e
        for e in Employee.objects.filter(account=user, deleted_at__isnull=True)
    }
    ordered: list[Employee] = []
    for emp_id in get_recent_employee_ids(request):
        emp = by_id.pop(emp_id, None)
        if emp is not None:
            ordered.append(emp)
    rest = sorted(
        by_id.values(),
        key=lambda e: (e.last_used_at is None, -(e.last_used_at.timestamp() if e.last_used_at else 0), e.full_name.casefold()),
    )
    ordered.extend(rest)
    return ordered[:limit]


def remember_recent_employee(request, employee: Employee) -> list[int]:
    ids = [employee.pk] + [i for i in get_recent_employee_ids(request) if i != employee.pk]
    return ids[:RECENT_LIMIT]


def set_current_employee(request, employee: Employee, response=None) -> Employee:
    request.session[SESSION_EMPLOYEE_ID] = employee.pk
    request.employee = employee
    employee.touch()
    ids = remember_recent_employee(request, employee)
    if response is not None:
        response.set_signed_cookie(
            RECENT_COOKIE,
            json.dumps(ids),
            max_age=RECENT_COOKIE_MAX_AGE,
            path='/',
            httponly=False,
            samesite='Lax',
        )
    else:
        request._pending_recent_employee_ids = ids
    return employee


def resolve_acting_employee(request, response=None) -> Employee | None:
    """Подтверждённый сотрудник для записывающего действия.

    Читает ``acting_employee_id`` / ``acting_employee_name`` из POST, иначе —
    текущего выбранного. Новое ФИО создаёт (или подцепляет) запись и
    переключает сессию на этого человека.
    """
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return None
    # Единоличная учётка: всегда единственный сотрудник, чужие ФИО из формы
    # игнорируем, чтобы случайно не создать второго.
    sole = sole_employee(user)
    if sole is not None:
        return set_current_employee(request, sole, response=response)
    if user.is_superuser:
        return current_employee_for_request(request)

    name = clean_full_name(request.POST.get('acting_employee_name', '') if hasattr(request, 'POST') else '')
    if name:
        employee = get_or_create_employee(user, name)
        return set_current_employee(request, employee, response=response)

    raw_id = (request.POST.get('acting_employee_id', '') if hasattr(request, 'POST') else '').strip()
    if raw_id:
        try:
            emp_id = int(raw_id)
        except ValueError:
            emp_id = None
        if emp_id:
            employee = (
                Employee.objects.filter(pk=emp_id, account=user, deleted_at__isnull=True).first()
            )
            if employee is not None:
                return set_current_employee(request, employee, response=response)

    return current_employee_for_request(request)


def posted_acting_identity(request) -> bool:
    """В POST уже указали сотрудника: имя или выбор из списка."""
    if not hasattr(request, 'POST'):
        return False
    name = clean_full_name(request.POST.get('acting_employee_name', ''))
    raw_id = (request.POST.get('acting_employee_id') or '').strip()
    return bool(name or raw_id)


def form_asks_identity(request) -> bool:
    """Форма сама просит представиться, отдельный экран не нужен."""
    if not hasattr(request, 'POST'):
        return False
    return 'acting_employee_name' in request.POST or 'acting_employee_id' in request.POST


def acting_employee_for_write(request):
    """Сотрудник для записывающего действия.

    Суперпользователь может действовать без представления.
    Иначе без сотрудника возвращает ``None``: вызывающий показывает форму снова.
    """
    acting = resolve_acting_employee(request)
    user = getattr(request, 'user', None)
    if acting is not None:
        return acting
    if user is not None and user.is_authenticated and user.is_superuser:
        return None
    from django.contrib import messages
    from django.utils.translation import gettext as _

    messages.error(request, _('Introduce yourself before this action.'))
    return None


def employee_display(employee: Employee | None, *, account=None) -> str:
    """ФИО сотрудника с подписью подразделения в скобках (компактный вид)."""
    if employee is None:
        if account is None:
            return ''
        return account.get_full_name() or account.username
    label = employee.account.get_full_name() or employee.account.username
    if label and label.casefold() != employee.full_name.casefold():
        return f'{employee.full_name} ({label})'
    return employee.full_name
