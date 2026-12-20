from __future__ import annotations

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from accounts.roles import ROLE_DISPLAY_NAMES, ROLE_WORKFLOW_ACTIONS, Role
from documents.entities import VersionStatus, WorkflowAction
from documents.workflow_rules import ANY_STATUS, TRANSITION_RULES, TransitionRule
from documents.workflow_ui import action_label, target_status_label

from .glossary import all_terms, get_term

# Основная цепочка согласования (для наглядной схемы)
MAIN_FLOW_STATUSES: tuple[VersionStatus, ...] = (
    VersionStatus.NEW,
    VersionStatus.ON_REVIEW,
    VersionStatus.NEEDS_FIX,
    VersionStatus.AGREED,
    VersionStatus.APPROVED,
    VersionStatus.ARCHIVED,
)

# Порядок ролей в справке. Администратор показывается, только если больше некому.
_HELP_ROLE_ORDER: tuple[Role, ...] = (
    Role.CURRICULUM_DEVELOPER,
    Role.REVIEWER,
    Role.MANAGER,
    Role.READER,
)


def roles_who_can(rule: TransitionRule) -> str:
    """Подпись «кто может» для перехода. Источник — та же матрица, что и права."""
    names = [
        ROLE_DISPLAY_NAMES[role]
        for role in _HELP_ROLE_ORDER
        if rule.action in ROLE_WORKFLOW_ACTIONS.get(role, frozenset())
    ]
    if not names and rule.action in ROLE_WORKFLOW_ACTIONS.get(Role.ADMINISTRATOR, frozenset()):
        names.append(ROLE_DISPLAY_NAMES[Role.ADMINISTRATOR])
    if not names and rule.action == WorkflowAction.HARD_DELETE:
        names.append(ROLE_DISPLAY_NAMES[Role.ADMINISTRATOR])
    return ', '.join(names) if names else '—'


def process_diagram_context(
    *,
    current_status: str | VersionStatus | None = None,
    include_transitions: bool = True,
    transition_targets: dict | None = None,
    document_type: str | None = None,
) -> dict:
    """Данные схемы процесса; current_status подсвечивает «Вы здесь».

    include_transitions=False — только этапы и подсказка (карточка документа).
    transition_targets: словарь «код статуса -> ссылка» допустимых переходов
    для текущего пользователя. None — статичная схема (справка); пустой
    словарь — карточка документа без доступных переходов (все этапы,
    кроме текущего, заблокированы).
    """
    from django.utils.translation import gettext as _

    targets: dict[str, str] | None = None
    if transition_targets is not None:
        targets = {
            (k.value if isinstance(k, VersionStatus) else str(k)): str(v)
            for k, v in transition_targets.items()
        }

    from documents.lifecycle import get_lifecycle_profile

    doc_type = document_type or 'plx'
    profile = get_lifecycle_profile(doc_type)
    current_code = ''
    if current_status is not None:
        current_code = (
            current_status.value
            if isinstance(current_status, VersionStatus)
            else str(current_status)
        )

    def _stage(code: str) -> dict:
        is_current = current_code == code
        stage = {
            'status': code,
            'label': target_status_label(code, document_type=doc_type),
            'is_current': is_current,
            'href': '',
            'disabled': False,
            'disabled_reason': '',
        }
        if targets is not None and not is_current:
            href = targets.get(code, '')
            if href:
                stage['href'] = href
            else:
                stage['disabled'] = True
                stage['disabled_reason'] = _('Transition to this status is currently unavailable')
        return stage

    side_codes = {VersionStatus.INVALID.value, VersionStatus.TRASHED.value}
    profile_codes = [item.code for item in profile.statuses]
    if profile_codes:
        stages = [_stage(code) for code in profile_codes if code not in side_codes]
        side_stages = [_stage(code) for code in profile_codes if code in side_codes]
    else:
        stages = [_stage(status.value) for status in MAIN_FLOW_STATUSES]
        side_stages = [
            _stage(status.value) for status in (VersionStatus.INVALID, VersionStatus.TRASHED)
        ]
    next_hint = ''
    if doc_type != 'plx':
        if current_code == VersionStatus.NEW.value:
            next_hint = 'Следующий шаг: утвердить документ.'
        elif current_code == VersionStatus.APPROVED.value:
            next_hint = 'Документ утверждён.'
        elif current_code == VersionStatus.TRASHED.value:
            next_hint = 'Документ в корзине. Его можно восстановить или окончательно удалить (администратор).'
    elif current_code == VersionStatus.NEW.value:
        next_hint = 'Следующий шаг: отправить план на проверку в учебный отдел.'
    elif current_code == VersionStatus.ON_REVIEW.value:
        next_hint = (
            'Сейчас план проверяет учебный отдел: согласует или отправит на доработку.'
        )
    elif current_code == VersionStatus.NEEDS_FIX.value:
        next_hint = 'Нужна доработка на кафедре, затем повторная отправка на проверку.'
    elif current_code == VersionStatus.AGREED.value:
        next_hint = (
            'Учебный отдел согласовал редакцию. Утверждение — когда получена печатная форма '
            'с печатью ректора. До этого редакцию можно вернуть на доработку.'
        )
    elif current_code == VersionStatus.APPROVED.value:
        next_hint = (
            'Получена печатная форма с печатью ректора. Эта редакция отгружается в резервное '
            'облако, а прежняя утверждённая редакция уходит в архив.'
        )
    elif current_code == VersionStatus.ARCHIVED.value:
        next_hint = 'Редакция в архиве — сохранена в истории.'
    elif current_code == VersionStatus.INVALID.value:
        next_hint = 'Файл не удалось прочитать. Загрузите исправленный файл или отправьте в корзину.'
    elif current_code == VersionStatus.TRASHED.value:
        next_hint = 'Документ в корзине. Его можно восстановить или окончательно удалить (администратор).'

    transitions = []
    if include_transitions:
        for rule in TRANSITION_RULES:
            from_label = (
                'Любой (кроме корзины)'
                if rule.from_status == ANY_STATUS
                else target_status_label(rule.from_status)
            )
            transitions.append(
                {
                    'from': from_label,
                    'to': target_status_label(rule.to_status),
                    'action': action_label(rule.action),
                    'roles': roles_who_can(rule),
                    'requires_comment': rule.requires_comment,
                }
            )
    return {
        'stages': stages,
        'side_stages': side_stages,
        'next_hint': next_hint,
        'current_status': current_code,
        'transitions': transitions,
    }


def help_index(request: HttpRequest) -> HttpResponse:
    return render(
        request,
        'helpcenter/index.html',
        {
            'terms': all_terms()[:12],
        },
    )


def how_it_works(request: HttpRequest) -> HttpResponse:
    return render(
        request,
        'helpcenter/how_it_works.html',
        {'process_diagram': process_diagram_context()},
    )


def about(request: HttpRequest) -> HttpResponse:
    return render(request, 'helpcenter/about.html')


def glossary_index(request: HttpRequest) -> HttpResponse:
    return render(request, 'helpcenter/glossary_index.html', {'terms': all_terms()})


def glossary_term(request: HttpRequest, slug: str) -> HttpResponse:
    term = get_term(slug)
    if term is None:
        raise Http404
    return render(request, 'helpcenter/glossary_term.html', {'term': term})
