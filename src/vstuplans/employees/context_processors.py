from __future__ import annotations

from django.http import HttpRequest

from .services import current_employee_for_request, recent_employees


def employee_context(request: HttpRequest) -> dict:
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return {
            'current_employee': None,
            'menu_employees': [],
            'current_account_label': '',
        }
    current = current_employee_for_request(request)
    return {
        'current_employee': current,
        'menu_employees': recent_employees(request, limit=10),
        'current_account_label': user.get_full_name() or user.username,
    }
