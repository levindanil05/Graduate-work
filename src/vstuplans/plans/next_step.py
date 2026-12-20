"""Подсказка о ближайшем действии по карточке документа.

Текст зависит от статуса редакции и от того, какие переходы доступны
текущему пользователю (роль + правила жизненного цикла уже применены
в ``list_allowed_transitions_for_user``).
"""
from __future__ import annotations

from django.urls import reverse
from django.utils.translation import gettext as _

from documents.entities import VersionStatus


def next_step_hint(
    status: str | VersionStatus | None,
    allowed_rules,
    roles=None,
    *,
    document_type: str | None = None,
    document_id=None,
) -> dict:
    """Вернуть подсказку: ``text``, ``kind`` (action|waiting|info|''), ``href``, ``button_label``."""
    if status is None:
        return {'text': '', 'kind': '', 'href': '', 'button_label': ''}
    code = status.value if isinstance(status, VersionStatus) else str(status)
    rules = list(allowed_rules or [])

    def _href(target_value: str) -> str:
        if document_id is None:
            return ''
        return reverse('plans:transition_status', args=[document_id]) + f'?target={target_value}'

    def _has_target(value: str) -> bool:
        return any(getattr(r.to_status, 'value', str(r.to_status)) == value for r in rules)

    if code == VersionStatus.NEW.value and document_type and document_type != 'plx':
        if _has_target(VersionStatus.APPROVED.value):
            return {
                'text': _('The draft is ready to approve.'),
                'kind': 'action',
                'href': _href(VersionStatus.APPROVED.value),
                'button_label': _('Approve'),
            }
        return {
            'text': _('Draft: this document is not approved yet.'),
            'kind': 'waiting',
            'href': '',
            'button_label': '',
        }

    if code == VersionStatus.NEW.value:
        if _has_target(VersionStatus.ON_REVIEW.value):
            return {
                'text': _(
                    'You uploaded a new version of the study plan. Send it for review?'
                ),
                'kind': 'action',
                'href': _href(VersionStatus.ON_REVIEW.value),
                'button_label': _('Send for review'),
            }
        return {
            'text': _(
                'Draft: the department has not sent it for review yet. '
                'It cannot be reviewed until it is sent for review.'
            ),
            'kind': 'waiting',
            'href': '',
            'button_label': '',
        }

    if code == VersionStatus.ON_REVIEW.value:
        if rules:
            return {
                'text': _('The plan is waiting for your review.'),
                'kind': 'action',
                'href': '',
                'button_label': '',
            }
        return {
            'text': _('Wait for review by the academic office.'),
            'kind': 'waiting',
            'href': '',
            'button_label': '',
        }

    if code == VersionStatus.NEEDS_FIX.value:
        if _has_target(VersionStatus.ON_REVIEW.value):
            return {
                'text': _(
                    'Edits are needed at the department, then send the plan for review again.'
                ),
                'kind': 'action',
                'href': _href(VersionStatus.ON_REVIEW.value),
                'button_label': _('Resubmit for review'),
            }
        return {
            'text': _('The department is addressing the remarks.'),
            'kind': 'waiting',
            'href': '',
            'button_label': '',
        }

    if code == VersionStatus.AGREED.value:
        if _has_target(VersionStatus.APPROVED.value):
            return {
                'text': _(
                    'The academic office has agreed the version. '
                    'Approval happens when the printed form with the rector stamp is received.'
                ),
                'kind': 'action',
                'href': _href(VersionStatus.APPROVED.value),
                'button_label': _('Approve'),
            }
        if rules:
            return {
                'text': _('The academic office has agreed the version.'),
                'kind': 'action',
                'href': '',
                'button_label': '',
            }
        return {
            'text': _('Approval is pending.'),
            'kind': 'waiting',
            'href': '',
            'button_label': '',
        }

    if code == VersionStatus.APPROVED.value and document_type and document_type != 'plx':
        return {
            'text': _('The document is approved.'),
            'kind': 'info',
            'href': '',
            'button_label': '',
        }

    if code == VersionStatus.APPROVED.value:
        return {
            'text': _(
                'The printed form with the rector stamp has been received. '
                'This version is sent to backup storage, and the previous approved version goes to the archive.'
            ),
            'kind': 'info',
            'href': '',
            'button_label': '',
        }

    if code == VersionStatus.ARCHIVED.value:
        return {
            'text': _('The version is in the archive — kept in history.'),
            'kind': 'info',
            'href': '',
            'button_label': '',
        }

    if code == VersionStatus.INVALID.value:
        if rules:
            return {
                'text': _(
                    'The file could not be read. Upload a corrected file or move it to trash.'
                ),
                'kind': 'action',
                'href': '',
                'button_label': '',
            }
        return {
            'text': _('The file could not be read.'),
            'kind': 'info',
            'href': '',
            'button_label': '',
        }

    if code == VersionStatus.TRASHED.value:
        return {
            'text': _(
                'The document is in trash. It can be restored or deleted permanently (administrator).'
            ),
            'kind': 'info',
            'href': '',
            'button_label': '',
        }

    # Неизвестный/прочий профиль вида документа.
    if rules:
        return {
            'text': _('An action is available for this document.'),
            'kind': 'action',
            'href': '',
            'button_label': '',
        }
    return {
        'text': _('Wait for the next step.'),
        'kind': 'waiting',
        'href': '',
        'button_label': '',
    }
