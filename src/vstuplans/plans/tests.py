from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from accounts.roles import Role
from documents.entities import VersionStatus, WorkflowAction
from documents.factory import build_document_service
from django.core.files.uploadedfile import SimpleUploadedFile

from documents.models import Document, DocumentRelation, DocumentVersion, DiscussionMessage
from documents.relations import bind_companion
from documents.services import UploadRequest
from documents.workflow_rules import TransitionRule
from employees.models import DepartmentAccountProfile
from employees.services import get_or_create_employee
from helpcenter.views import process_diagram_context
from plans.next_step import next_step_hint

User = get_user_model()


def _rule(to_status):
    return TransitionRule(
        from_status=VersionStatus.NEW,
        to_status=to_status,
        action=WorkflowAction.SUBMIT,
    )


class NextStepHintTests(TestCase):
    def test_new_with_submit_is_action(self):
        hint = next_step_hint(
            VersionStatus.NEW,
            [_rule(VersionStatus.ON_REVIEW)],
            document_type='plx',
            document_id=uuid4(),
        )
        self.assertEqual(hint['kind'], 'action')
        self.assertIn('target=on_review', hint['href'])

    def test_new_without_submit_is_waiting_draft(self):
        hint = next_step_hint(VersionStatus.NEW, [], document_type='plx', document_id=uuid4())
        self.assertEqual(hint['kind'], 'waiting')
        self.assertEqual(hint['href'], '')

    def test_on_review_without_rules_is_waiting(self):
        hint = next_step_hint(VersionStatus.ON_REVIEW, [], document_type='plx')
        self.assertEqual(hint['kind'], 'waiting')


class ProcessDiagramTests(TestCase):
    def test_targets_make_link_and_disabled(self):
        diagram = process_diagram_context(
            current_status=VersionStatus.NEW,
            include_transitions=False,
            transition_targets={'on_review': '/transition/?target=on_review'},
        )
        by_status = {s['status']: s for s in diagram['stages']}
        self.assertTrue(by_status['new']['is_current'])
        self.assertEqual(by_status['new']['href'], '')
        self.assertEqual(by_status['on_review']['href'], '/transition/?target=on_review')
        self.assertFalse(by_status['on_review']['disabled'])
        self.assertTrue(by_status['approved']['disabled'])
        self.assertTrue(by_status['approved']['disabled_reason'])

    def test_static_diagram_has_no_disabled(self):
        diagram = process_diagram_context(current_status=VersionStatus.NEW)
        self.assertTrue(all(not s['disabled'] for s in diagram['stages']))


class EmployeeAttributionViewTests(TestCase):
    def setUp(self):
        for role in Role:
            Group.objects.get_or_create(name=role.value)
        self.user = User.objects.create_user(username='dev1', password='x')
        self.user.groups.add(Group.objects.get(name=Role.CURRICULUM_DEVELOPER.value))
        self.document = Document.objects.create(
            document_type='plx',
            canonical_name='plan_test.plx',
        )
        self.version = DocumentVersion.objects.create(
            document=self.document,
            status=VersionStatus.NEW.value,
            version_number=1,
            source_filename='plan_test.plx',
            storage_key='',
            content_hash='hash1',
        )
        self.document.current_version = self.version
        self.document.save()

    def test_write_post_without_employee_redirects_to_who(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse('plans:transition_status', args=[self.document.id]),
            {'target_status': 'on_review'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('employees:who'), response.url)

    def test_resubmit_without_comment_checkbox_is_rejected(self):
        self.version.status = 'needs_fix'
        self.version.save(update_fields=['status'])
        employee = get_or_create_employee(self.user, 'Повторно Отправляющий Тестович')
        self.client.force_login(self.user)
        self.client.post(reverse('employees:who'), {'full_name': employee.full_name, 'next': '/'})
        response = self.client.post(
            reverse('plans:transition_status', args=[self.document.id]),
            {'target_status': 'on_review', 'action_comment': ''},
        )
        self.assertEqual(response.status_code, 200)
        self.version.refresh_from_db()
        self.assertEqual(self.version.status, 'needs_fix')

    def test_resubmit_with_checkbox_without_comment_succeeds(self):
        self.version.status = 'needs_fix'
        self.version.save(update_fields=['status'])
        employee = get_or_create_employee(self.user, 'Повторно Отправляющий Тестович')
        self.client.force_login(self.user)
        self.client.post(reverse('employees:who'), {'full_name': employee.full_name, 'next': '/'})
        response = self.client.post(
            reverse('plans:transition_status', args=[self.document.id]),
            {
                'target_status': 'on_review',
                'action_comment': '',
                'allow_without_comment': 'on',
            },
        )
        self.assertEqual(response.status_code, 302)
        self.version.refresh_from_db()
        self.assertEqual(self.version.status, 'on_review')

    def test_read_without_employee_is_allowed(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('plans:document_detail', args=[self.document.id]))
        self.assertEqual(response.status_code, 200)

    def test_upload_page_shows_who_confirm(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('plans:upload_plx'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Феоктистов Владилен Никонорович')
        self.assertContains(response, 'Не вы?')

    def test_who_confirm_short_line_and_collapsed_details(self):
        employee = get_or_create_employee(self.user, 'Короткий Блок Блокович')
        self.client.force_login(self.user)
        self.client.post(reverse('employees:who'), {'full_name': employee.full_name, 'next': '/'})
        response = self.client.get(reverse('plans:upload_plx'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Новая редакция будет загружена от имени:')
        self.assertContains(response, 'who-confirm-acting')
        self.assertContains(response, 'Короткий Блок Блокович')
        self.assertContains(response, 'Не вы?')
        self.assertNotContains(response, 'who-confirm-details open')

    def test_discussion_who_confirm_action_text(self):
        employee = get_or_create_employee(self.user, 'Комментирующий Коммент Комментович')
        self.client.force_login(self.user)
        self.client.post(reverse('employees:who'), {'full_name': employee.full_name, 'next': '/'})
        response = self.client.get(
            f"{reverse('plans:document_detail', args=[self.document.id])}?tab=discussion"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Комментарий будет отправлен от имени:')
        self.assertContains(response, 'Комментирующий Коммент Комментович')

    def test_discussion_with_new_employee_name(self):
        employee = get_or_create_employee(self.user, 'Пишущий Пиши Пишевич')
        self.client.force_login(self.user)
        # Представиться через реальный экран (сессия + cookie).
        self.client.post(reverse('employees:who'), {'full_name': employee.full_name, 'next': '/'})
        response = self.client.post(
            f"{reverse('plans:document_detail', args=[self.document.id])}?tab=discussion",
            {
                'action': 'discussion',
                'message': 'Комментарий сотрудника',
                'acting_employee_name': 'Второй Второй Второйович',
            },
        )
        self.assertEqual(response.status_code, 302)
        message = DiscussionMessage.objects.get()
        self.assertEqual(message.author_employee.full_name, 'Второй Второй Второйович')
        self.assertEqual(message.author_name, 'Второй Второй Второйович')
        self.assertEqual(message.author_account_label, self.user.username)

    def test_sole_account_discussion_without_employee_fields(self):
        # Единоличная учётка: сотрудник привязан серверно, представлять себя
        # не нужно — сообщение пишется на единственного сотрудника.
        sole = get_or_create_employee(self.user, 'Единоличный Автор Авторович')
        DepartmentAccountProfile.objects.update_or_create(
            account=self.user, defaults={'many_employees': False}
        )
        self.client.force_login(self.user)
        page = self.client.get(
            f"{reverse('plans:document_detail', args=[self.document.id])}?tab=discussion"
        )
        self.assertContains(page, 'Комментарий будет отправлен от имени:')
        self.assertContains(page, 'Единоличный Автор Авторович')
        self.assertNotContains(page, 'Не вы?')
        response = self.client.post(
            f"{reverse('plans:document_detail', args=[self.document.id])}?tab=discussion",
            {'action': 'discussion', 'message': 'Сообщение единоличного'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('/employees/', response.url)
        message = DiscussionMessage.objects.get()
        self.assertEqual(message.author_employee_id, sole.pk)


class UploadAttributionTests(TestCase):
    _sample = (
        Path(__file__).resolve().parents[3]
        / 'userfiles'
        / 'ХТФ'
        / 'ПЭБЖ'
        / 'Ucheb_plan_18.03.02_P_OOS_O_NOR_HTF_PEBG_2021.plx'
    )

    def setUp(self):
        for role in Role:
            Group.objects.get_or_create(name=role.value)
        self.user = User.objects.create_user(username='uploader1', password='x')
        self.user.groups.add(Group.objects.get(name=Role.ADMINISTRATOR.value))
        self.employee = get_or_create_employee(self.user, 'Загружающий Загружа Загружевич')

    def test_upload_records_employee_and_original_filename(self):
        if not self._sample.exists():
            self.skipTest('sample PLX not found')
        fd, name = tempfile.mkstemp(suffix='.plx')
        import os

        os.close(fd)
        tmp = Path(name)
        shutil.copy2(self._sample, tmp)
        try:
            service = build_document_service()
            result = service.upload_new_document(
                UploadRequest(
                    user_id=self.user.id,
                    document_type='plx',
                    file_path=tmp,
                    source_filename='canonical_name.plx',
                    employee_id=self.employee.pk,
                    original_filename='Мой план (черновик).plx',
                )
            )
            version = DocumentVersion.objects.get(pk=result.version_id)
            self.assertEqual(version.created_by_employee_id, self.employee.pk)
            self.assertEqual(version.original_filename, 'Мой план (черновик).plx')
            self.assertEqual(version.uploader_name, 'Загружающий Загружа Загружевич')
            self.assertEqual(version.uploader_account_label, self.user.username)

            service.transition_version_status(
                version_id=version.id,
                actor_user_id=self.user.id,
                target_status=VersionStatus.ON_REVIEW,
                action_comment='',
                allow_without_comment=True,
                actor_employee_id=self.employee.pk,
            )
            transition = version.workflow_transitions.get()
            self.assertEqual(transition.actor_employee_id, self.employee.pk)
        finally:
            tmp.unlink(missing_ok=True)


class CompanionRedirectTests(TestCase):
    """После загрузки связанного документа возвращаемся на вкладку связанных."""

    def setUp(self):
        for role in Role:
            Group.objects.get_or_create(name=role.value)
        self.admin = User.objects.create_user(
            username='rootadmin', password='x', is_staff=True, is_superuser=True
        )
        self.admin.groups.add(Group.objects.get(name=Role.ADMINISTRATOR.value))
        self.client.force_login(self.admin)
        self.primary = Document.objects.create(document_type='plx', canonical_name='plan_redirect.plx')
        self.v1 = DocumentVersion.objects.create(
            document=self.primary, status='new', version_number=1,
            source_filename='plan_redirect.plx', storage_key='rk1', content_hash='rh1',
        )
        self.v2 = DocumentVersion.objects.create(
            document=self.primary, status='new', version_number=2,
            source_filename='plan_redirect.plx', storage_key='rk2', content_hash='rh2',
        )
        self.primary.current_version = self.v2
        self.primary.save(update_fields=['current_version'])

    def _companions_tab_url(self) -> str:
        return f"{reverse('plans:document_detail', args=[self.primary.id])}?tab=companions"

    def _make_companion(self, name='form.pdf') -> Document:
        companion = Document.objects.create(document_type='printed_form', canonical_name=name)
        version = DocumentVersion.objects.create(
            document=companion, status='new', version_number=1,
            source_filename=name, storage_key=f'sk-{name}', content_hash=f'h-{name}',
            created_by_user_id=self.admin.id,
        )
        companion.current_version = version
        companion.save(update_fields=['current_version'])
        return companion

    def test_upload_success_redirects_to_companions_tab(self):
        url = (
            f"{reverse('plans:upload_companion', args=[self.primary.id])}"
            f"?slot=printed_form&version_id={self.v1.id}"
        )
        response = self.client.post(url, {
            'companion_file': SimpleUploadedFile('form.pdf', b'%PDF-1.4', content_type='application/pdf'),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self._companions_tab_url())
        self.assertTrue(
            DocumentRelation.objects.filter(target_document=self.primary, is_current=True).exists()
        )

    def test_upload_wrong_extension_redirects_to_companions_tab(self):
        url = (
            f"{reverse('plans:upload_companion', args=[self.primary.id])}"
            f"?slot=printed_form&version_id={self.v1.id}"
        )
        response = self.client.post(url, {
            'companion_file': SimpleUploadedFile('form.txt', b'hi', content_type='text/plain'),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self._companions_tab_url())
        self.assertFalse(DocumentRelation.objects.filter(target_document=self.primary).exists())

    def test_rebind_success_redirects_to_companions_tab(self):
        companion = self._make_companion()
        relation = bind_companion(
            companion=companion, primary=self.primary,
            slot_code='printed_form', target_version=self.v1,
        )
        url = f"{reverse('plans:rebind_companion', args=[self.primary.id])}?slot=printed_form"
        response = self.client.post(url, {
            'relation_id': relation.id, 'version_id': self.v2.id,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self._companions_tab_url())

    def test_new_version_of_linked_companion_redirects_to_primary_companions(self):
        companion = self._make_companion()
        bind_companion(
            companion=companion, primary=self.primary,
            slot_code='printed_form', target_version=self.v1,
        )
        response = self.client.post(
            reverse('plans:upload_companion_version', args=[companion.id]),
            {'companion_file': SimpleUploadedFile('form2.pdf', b'%PDF-1.4', content_type='application/pdf')},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self._companions_tab_url())
