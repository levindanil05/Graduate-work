from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from .models import Employee
from .services import (
    FULL_NAME_PLACEHOLDER,
    active_employees,
    clean_full_name,
    current_employee_for_request,
    get_or_create_employee,
    recent_employees,
    removal_vote_threshold,
    toggle_removal_vote,
    rename_employee,
    set_current_employee,
    sole_account_applies,
    sole_employee,
)


def _safe_next(request: HttpRequest) -> str:
    raw = (
        request.GET.get('next')
        or request.POST.get('next')
        or ''
    ).strip()
    if raw.startswith('/') and not raw.startswith('//'):
        path = raw.split('?', 1)[0]
        if path == '/employees' or path.startswith('/employees/'):
            return '/'
        return raw
    return '/'


def _employee_rows(account, current) -> list[dict]:
    threshold = removal_vote_threshold()
    rows = []
    employees = list(
        Employee.objects.filter(account=account)
        .prefetch_related('removal_votes')
        .order_by('full_name')
    )
    for emp in employees:
        voter_ids = {vote.voter_id for vote in emp.removal_votes.all()}
        rows.append(
            {
                'employee': emp,
                'votes': len(voter_ids),
                'threshold': threshold,
                'is_current': current is not None and emp.pk == current.pk,
                'is_deleted': emp.is_deleted,
                'voted_by_current': current is not None and current.pk in voter_ids,
            }
        )
    return rows


@login_required
@require_http_methods(['GET', 'POST'])
def who_view(request: HttpRequest) -> HttpResponse:
    next_url = _safe_next(request)
    if sole_account_applies(request.user):
        # Единоличная учётка: сотрудник один и привязан к самой учётке.
        # Есть — сразу дальше; ещё нет — упрощённая форма только с ФИО.
        sole = sole_employee(request.user)
        if sole is not None:
            response = redirect(next_url)
            set_current_employee(request, sole, response=response)
            return response
        if request.method == 'POST':
            full_name = clean_full_name(request.POST.get('full_name', ''))
            if full_name:
                employee = get_or_create_employee(request.user, full_name)
                response = redirect(next_url)
                set_current_employee(request, employee, response=response)
                messages.success(
                    request,
                    _('You are signed in as %(name)s') % {'name': employee.full_name},
                )
                return response
            messages.error(request, _('Enter your full name.'))
        return render(
            request,
            'employees/who.html',
            {
                'next_url': next_url,
                'sole': True,
                'recent': [],
                'all_employees': [],
                'current_employee': None,
                'placeholder': FULL_NAME_PLACEHOLDER,
                'entered_name': request.POST.get('full_name', '') if request.method == 'POST' else '',
            },
        )
    if request.method == 'POST':
        employee_id = (request.POST.get('employee_id') or '').strip()
        full_name = clean_full_name(request.POST.get('full_name', ''))
        employee = None
        if full_name:
            employee = get_or_create_employee(request.user, full_name)
        elif employee_id:
            employee = get_object_or_404(
                Employee, pk=employee_id, account=request.user, deleted_at__isnull=True
            )
        if employee is not None:
            response = redirect(next_url)
            set_current_employee(request, employee, response=response)
            messages.success(
                request,
                _('You are signed in as %(name)s') % {'name': employee.full_name},
            )
            return response
        messages.error(request, _('Choose yourself from the list or enter your full name.'))
    return render(
        request,
        'employees/who.html',
        {
            'next_url': next_url,
            'sole': False,
            'recent': recent_employees(request, limit=10),
            'all_employees': active_employees(request.user),
            'current_employee': current_employee_for_request(request),
            'placeholder': FULL_NAME_PLACEHOLDER,
            'entered_name': request.POST.get('full_name', '') if request.method == 'POST' else '',
        },
    )


@login_required
@require_http_methods(['GET', 'POST'])
def employee_list_view(request: HttpRequest) -> HttpResponse:
    current = current_employee_for_request(request)
    sole_mode = sole_account_applies(request.user)
    users_next = _safe_next(request)
    if request.method == 'POST':
        action = request.POST.get('action', '')
        emp_id = (request.POST.get('employee_id') or '').strip()
        if not emp_id:
            messages.error(request, _('Employee is not specified.'))
            return redirect('employees:list')
        employee = get_object_or_404(Employee, pk=emp_id, account=request.user)

        if sole_mode and action in ('select', 'vote_remove', 'restore'):
            # Единоличная учётка: переключаться и удалять некого и незачем,
            # доступно только переименование ниже.
            messages.error(
                request,
                _('This account has only one employee. Switching and removal are unavailable.'),
            )
            return redirect('employees:list')

        if action == 'select':
            if employee.is_deleted:
                messages.error(request, _('This employee was removed from the list.'))
                return redirect('employees:list')
            response = redirect(users_next if users_next != '/' else request.path)
            set_current_employee(request, employee, response=response)
            messages.success(
                request,
                _('You are signed in as %(name)s') % {'name': employee.full_name},
            )
            return response

        if action == 'rename':
            new_name = clean_full_name(request.POST.get('full_name', ''))
            try:
                rename_employee(employee, new_name)
                messages.success(request, _('Employee name updated.'))
            except ValueError as exc:
                messages.error(request, str(exc))
            return redirect('employees:list')

        if action == 'vote_remove':
            if current is None:
                from urllib.parse import quote

                return redirect(f"{_who_url()}?next={quote(request.path, safe='/')}")
            try:
                state, count = toggle_removal_vote(employee, current)
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect('employees:list')
            threshold = removal_vote_threshold()
            if state == 'removed':
                messages.success(request, _('Employee removed from the list.'))
            elif state == 'revived':
                messages.success(
                    request,
                    _(
                        'Employee restored to the list. '
                        'Removal votes: %(count)s of %(threshold)s.'
                    )
                    % {'count': count, 'threshold': threshold},
                )
            elif state == 'retracted':
                messages.success(request, _('Your removal vote has been withdrawn.'))
            else:
                messages.warning(
                    request,
                    _('Removal vote counted: %(count)s of %(threshold)s.')
                    % {'count': count, 'threshold': threshold},
                )
            return redirect('employees:list')

        if action == 'restore':
            # Ручное восстановление доступно на странице списка как «я снова в списке»
            # через представление (get_or_create снимает удаление).
            employee = get_or_create_employee(request.user, employee.full_name)
            response = redirect(request.path)
            set_current_employee(request, employee, response=response)
            messages.success(request, _('Employee restored in the list.'))
            return response

        messages.error(request, _('Unknown action.'))
        return redirect('employees:list')

    return render(
        request,
        'employees/list.html',
        {
            'rows': _employee_rows(request.user, current),
            'sole': sole_mode,
            'current_employee': current,
            'threshold': removal_vote_threshold(),
            'placeholder': FULL_NAME_PLACEHOLDER,
            'next_url': _safe_next(request),
        },
    )


def _who_url() -> str:
    from django.urls import reverse

    return reverse('employees:who')
