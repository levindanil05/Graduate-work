from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.urls import reverse

from accounts.permissions import user_can_view_of_type, user_roles
from accounts.roles import Role
from documents.lifecycle import get_lifecycle_profile
from documents.models import DiscussionMessage, Document, DocumentVersion, FixRequest, WorkflowTransition
from external_sync.models import SyncRunOrigin

from .models import Audience, NotificationEvent, NotificationRule, UserNotification

_REVIEW_ACTIONS = {'agree', 'approve', 'request_fix'}


def _deliver(*, recipient_id: int | None, key: str, title: str, body: str, link: str) -> None:
    if not recipient_id or recipient_id <= 0:
        return
    user = get_user_model().objects.filter(pk=recipient_id, is_active=True).first()
    if user is None:
        return
    UserNotification.objects.get_or_create(
        recipient=user,
        idempotency_key=key,
        defaults={'title': title, 'body': body, 'link': link},
    )


def _real_users(user_ids) -> set[int]:
    result = set()
    for user_id in user_ids:
        if isinstance(user_id, int) and user_id > 0:
            result.add(user_id)
    return result


def audiences_for_version(version: DocumentVersion, names: set[str]) -> set[int]:
    recipients: set[int] = set()
    transitions = WorkflowTransition.objects.filter(document_version=version)
    messages = DiscussionMessage.objects.filter(about_version=version, is_system=False)
    if Audience.UPLOADER in names:
        recipients |= _real_users([version.created_by_user_id])
    if Audience.FIX_REQUESTER in names:
        requester_ids = FixRequest.objects.filter(
            Q(source_version=version) | Q(response_version=version)
        ).values_list('requester_id', flat=True)
        recipients |= _real_users(requester_ids)
    if Audience.REVIEWERS in names:
        recipients |= _real_users(
            transitions.filter(action__in=_REVIEW_ACTIONS).values_list('actor_id', flat=True)
        )
    if Audience.CORRECTION_AUTHOR in names:
        response = FixRequest.objects.filter(response_version=version).first()
        if response is not None:
            recipients |= _real_users([version.created_by_user_id])
    if Audience.PARTICIPANTS in names:
        recipients |= _real_users(transitions.values_list('actor_id', flat=True))
        recipients |= _real_users(messages.values_list('author_id', flat=True))
        recipients |= _real_users([version.created_by_user_id])
    return recipients


def describe_participants(document: Document) -> list[dict[str, str]]:
    """Участники согласования текущей редакции — по конкретным сотрудникам.

    Одна учётка подразделения общая, поэтому показываем не учётку, а человека:
    сначала сотрудник (ФИО + подпись учётки), иначе — пользователь учётки.
    Каждая операция представлена один раз — её последним исполнителем;
    полная история действий остаётся в таблице «Рабочий процесс» ниже.
    """
    version = document.current_version
    if version is None:
        return []
    labels = {
        Audience.UPLOADER: 'Загрузил редакцию',
        Audience.FIX_REQUESTER: 'Отправил на доработку',
        Audience.REVIEWERS: 'Проверил',
        Audience.CORRECTION_AUTHOR: 'Загрузил исправления',
    }
    # code -> (employee_id, user_id) последнего исполнителя операции
    latest: dict[str, tuple[int | None, int | None]] = {
        Audience.UPLOADER: (version.created_by_employee_id, version.created_by_user_id),
    }
    fix_requester = (
        FixRequest.objects.filter(Q(source_version=version) | Q(response_version=version))
        .order_by('-created_at', '-pk')
        .values('requester_employee_id', 'requester_id')
        .first()
    )
    if fix_requester is not None:
        latest[Audience.FIX_REQUESTER] = (
            fix_requester['requester_employee_id'],
            fix_requester['requester_id'],
        )
    reviewer = (
        WorkflowTransition.objects.filter(
            document_version=version, action__in=_REVIEW_ACTIONS
        )
        .order_by('-created_at', '-pk')
        .values('actor_employee_id', 'actor_id')
        .first()
    )
    if reviewer is not None:
        latest[Audience.REVIEWERS] = (reviewer['actor_employee_id'], reviewer['actor_id'])
    if FixRequest.objects.filter(response_version=version).exists():
        latest[Audience.CORRECTION_AUTHOR] = (
            version.created_by_employee_id,
            version.created_by_user_id,
        )

    from employees.models import Employee

    employee_ids = {employee_id for employee_id, _ in latest.values() if employee_id}
    user_ids = {
        user_id for _, user_id in latest.values() if user_id and user_id > 0
    }
    employees = {
        employee.pk: employee
        for employee in Employee.objects.filter(pk__in=employee_ids).select_related('account')
    } if employee_ids else {}
    users = get_user_model().objects.in_bulk(sorted(user_ids)) if user_ids else {}

    rows = []
    for code, label in labels.items():
        employee_id, user_id = latest.get(code, (None, None))
        employee = employees.get(employee_id) if employee_id else None
        user = users.get(user_id) if user_id else None
        if employee is not None:
            rows.append(
                {'role': label, 'name': employee.full_name, 'account_label': employee.account_label}
            )
        elif user is not None:
            rows.append(
                {
                    'role': label,
                    'name': user.get_full_name() or user.username,
                    'account_label': '',
                }
            )
    return rows


def _rule_matches_live_profile(rule: NotificationRule) -> bool:
    if rule.event != NotificationEvent.TRANSITION:
        return True
    profile = get_lifecycle_profile(rule.document_type)
    matches = [
        item
        for item in profile.transitions
        if (not rule.from_status or item.from_status == rule.from_status)
        and (not rule.to_status or item.to_status == rule.to_status)
        and (not rule.action or item.action == rule.action)
    ]
    if rule.from_status or rule.to_status or rule.action:
        return bool(matches)
    return True


def _matching_rules(document_type: str, event: str, **filters) -> list[NotificationRule]:
    rules = []
    for rule in NotificationRule.objects.filter(document_type=document_type, event=event, enabled=True):
        if rule.from_status and rule.from_status != filters.get('from_status'):
            continue
        if rule.to_status and rule.to_status != filters.get('to_status'):
            continue
        if rule.action and rule.action != filters.get('action'):
            continue
        if not _rule_matches_live_profile(rule):
            continue
        rules.append(rule)
    return rules


def notify_transition(*, document_id, version_id, transition_id, actor_user_id: int | None) -> None:
    document = Document.objects.filter(pk=document_id).first()
    version = DocumentVersion.objects.filter(pk=version_id).first()
    transition = WorkflowTransition.objects.filter(pk=transition_id).first()
    if document is None or version is None or transition is None:
        return
    rules = _matching_rules(
        document.document_type,
        NotificationEvent.TRANSITION,
        from_status=transition.from_status,
        to_status=transition.to_status,
        action=transition.action,
    )
    names = {name for rule in rules for name in (rule.audiences or [])}
    link = reverse('plans:document_detail', args=[document.id]) + '?tab=workflow'
    title = f'{document.canonical_name}: {transition.from_status} → {transition.to_status}'
    body = transition.action_comment or ''
    for user_id in audiences_for_version(version, names):
        if user_id == actor_user_id or not user_can_view_of_type(user_id, document.document_type):
            continue
        _deliver(
            recipient_id=user_id,
            key=f'transition:{transition.id}:{user_id}',
            title=title,
            body=body,
            link=link,
        )


def notify_discussion(*, document_id, version_id, message_id, author_user_id: int | None) -> None:
    document = Document.objects.filter(pk=document_id).first()
    version = DocumentVersion.objects.filter(pk=version_id).first()
    message = DiscussionMessage.objects.filter(pk=message_id).first()
    if document is None or version is None or message is None:
        return
    rules = _matching_rules(document.document_type, NotificationEvent.DISCUSSION)
    names = {name for rule in rules for name in (rule.audiences or [])}
    link = reverse('plans:document_detail', args=[document.id]) + '?tab=discussion'
    for user_id in audiences_for_version(version, names):
        if user_id == author_user_id or not user_can_view_of_type(user_id, document.document_type):
            continue
        _deliver(
            recipient_id=user_id,
            key=f'discussion:{message.id}:{user_id}',
            title=f'Новое сообщение: {document.canonical_name}',
            body=message.message,
            link=link,
        )


def _administrators():
    User = get_user_model()
    return User.objects.filter(is_active=True).filter(
        Q(is_superuser=True) | Q(groups__name=Role.ADMINISTRATOR.value)
    ).distinct()


def notify_sync_finished(sync_run) -> None:
    origin = sync_run.origin
    manual = origin in {SyncRunOrigin.MANUAL_UI, SyncRunOrigin.MANUAL_CLI}
    meaningful = any(
        (
            sync_run.imported_count,
            sync_run.published_count,
            sync_run.archived_count,
            sync_run.duplicates_count,
            sync_run.conflicts_count,
            sync_run.errors_count,
        )
    )
    if not manual and not meaningful:
        return
    name = sync_run.connection_name or sync_run.connection.name
    link = reverse('plans:sync_run_detail', args=[sync_run.id])
    title = f'Синхронизация «{name}»: {sync_run.get_status_display()}'
    unchanged = (
        'не проверялось'
        if sync_run.unchanged_plans_count is None
        else str(sync_run.unchanged_plans_count)
    )
    body = (
        f'Импортировано: {sync_run.imported_count}, опубликовано: {sync_run.published_count}, '
        f'ошибки: {sync_run.errors_count}, без изменений: {unchanged}.'
    )
    for user in _administrators():
        if Role.ADMINISTRATOR not in user_roles(user.pk) and not user.is_superuser:
            continue
        _deliver(
            recipient_id=user.pk,
            key=f'sync:{sync_run.id}:{sync_run.status}:{user.pk}',
            title=title,
            body=body,
            link=link,
        )
