"""Текущий сотрудник подразделения на запросе.

Просмотр свободен. Записывающие POST-действия (загрузка, комментарий,
смена статуса, пояснение, корзины массового редактирования) требуют
представиться: без выбранного сотрудника — перенаправление на «Кто вы?».
Суперпользователь исключён. У единоличной учётки единственный сотрудник
подхватывается из БД без сессии, поэтому редиректа не происходит.
"""
from __future__ import annotations

from urllib.parse import quote

from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from .services import (
    current_employee_for_request,
    form_asks_identity,
    posted_acting_identity,
)

_EXEMPT_PATH_PREFIXES = (
    '/accounts/',
    '/employees/',
    '/help/',
    '/admin/',
    '/static/',
    '/healthz',
)
_EXEMPT_EXACT = {
    '/accounts/login/',
    '/accounts/logout/',
}


def _is_write_path(path: str) -> bool:
    if path in _EXEMPT_EXACT:
        return False
    if any(path.startswith(p) for p in _EXEMPT_PATH_PREFIXES):
        return False
    # Загрузка планов и компаньонов.
    if path.startswith('/upload'):
        return True
    if '/companions/upload' in path or '/upload-version' in path:
        return True
    # Смена статуса и массовые действия реестра.
    if path.endswith('/transition/'):
        return True
    if path.startswith('/plans/bulk') or path.startswith('/plans/trash'):
        return True
    # Карточка документа: POST — обсуждение/пояснение/переименование.
    if path.startswith('/doc/'):
        return True
    return False


class EmployeeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request.employee = None
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated:
            request.employee = current_employee_for_request(request)

        if (
            request.method == 'POST'
            and user is not None
            and user.is_authenticated
            and not user.is_superuser
            and request.employee is None
            and _is_write_path(request.path)
        ):
            if posted_acting_identity(request) or form_asks_identity(request):
                pass
            else:
                who_url = reverse('employees:who')
                next_url = quote(request.get_full_path(), safe='/')
                return redirect(f'{who_url}?next={next_url}')

        response = self.get_response(request)

        pending_ids = getattr(request, '_pending_recent_employee_ids', None)
        if pending_ids is not None and user is not None and user.is_authenticated:
            import json

            from .services import RECENT_COOKIE, RECENT_COOKIE_MAX_AGE

            response.set_signed_cookie(
                RECENT_COOKIE,
                json.dumps(pending_ids),
                max_age=RECENT_COOKIE_MAX_AGE,
                path='/',
                httponly=False,
                samesite='Lax',
            )
        return response
