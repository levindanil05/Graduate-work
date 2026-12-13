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
from documents.models import Document, DocumentVersion, DiscussionMessage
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

    def test_read_without_employee_is_allowed(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('plans:document_detail', args=[self.document.id]))
        self.assertEqual(response.status_code, 200)

    def test_upload_page_shows_who_confirm(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('plans:upload_plx'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Феоктистов Владилен Никонорович')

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
        DepartmentAccountProfile.objects.create(account=self.user, many_employees=False)
        self.client.force_login(self.user)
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
