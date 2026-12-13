from __future__ import annotations

from django.http import HttpRequest

from .services import current_employee_for_request, recent_employees, sole_account_applies


def employee_context(req: HttpRequest) -> dict:
    user = getattr(req, 'user', None)
    if not user or not user.is_authenticated:
        return {
            'current_employee': None,
            'menu_employees': [],
            'current_account_label': '',
            'account_sole': False,
        }
    cur = current_employee_for_request(req)
    return {
        'current_employee': cur,
        'menu_employees': recent_employees(req, limit=10),
        'current_account_label': user.get_full_name() or user.username,
        'account_sole': sole_account_applies(user),
    }
