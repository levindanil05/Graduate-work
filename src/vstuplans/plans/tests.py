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
from employees.models import DepartmentAccountProfile, Employee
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
        self.assertIn('кафедра', str(hint['text']))

    def test_printed_form_draft_does_not_mention_department(self):
        hint = next_step_hint(VersionStatus.NEW, [], document_type='printed_form', document_id=uuid4())
        self.assertEqual(hint['kind'], 'waiting')
        self.assertNotIn('кафедра', str(hint['text']))
        self.assertIn('не утверждён', str(hint['text']))

    def test_approve_action_label_is_short(self):
        from documents.workflow_ui import action_label

        self.assertEqual(action_label('approve'), 'Утвердить')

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

    def test_printed_form_diagram_uses_short_lifecycle(self):
        diagram = process_diagram_context(
            current_status=VersionStatus.NEW,
            include_transitions=False,
            document_type='printed_form',
        )
        labels = [stage['label'] for stage in diagram['stages']]
        self.assertEqual(labels, ['Черновик', 'Утверждён'])
        self.assertEqual([stage['status'] for stage in diagram['side_stages']], ['trashed'])
        self.assertNotIn('На проверке', labels)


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
        self.assertIn('next=', response.url)
        self.assertNotIn('?tab=', response.url.split('next=', 1)[-1])

    def test_discussion_without_prior_who_saves_name_and_message(self):
        self.client.force_login(self.user)
        response = self.client.post(
            f"{reverse('plans:document_detail', args=[self.document.id])}?tab=discussion",
            {
                'action': 'discussion',
                'message': 'Сообщение до представления',
                'acting_employee_name': 'Новый Автор Авторович',
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(reverse('employees:who'), response.url)
        message = DiscussionMessage.objects.get()
        self.assertEqual(message.message, 'Сообщение до представления')
        self.assertEqual(message.author_employee.full_name, 'Новый Автор Авторович')
        self.assertEqual(self.client.session.get('employee_id'), message.author_employee_id)

    def test_discussion_without_name_keeps_message(self):
        self.client.force_login(self.user)
        response = self.client.post(
            f"{reverse('plans:document_detail', args=[self.document.id])}?tab=discussion",
            {
                'action': 'discussion',
                'message': 'Текст не должен пропасть',
                'acting_employee_name': '',
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Сначала представьтесь')
        self.assertContains(response, 'Текст не должен пропасть')
        self.assertFalse(DiscussionMessage.objects.exists())

    def test_transition_with_name_without_prior_who(self):
        self.user.groups.add(Group.objects.get(name=Role.REVIEWER.value))
        self.client.force_login(self.user)
        response = self.client.post(
            reverse('plans:transition_status', args=[self.document.id]),
            {
                'target_status': 'on_review',
                'action_comment': 'Прошу проверить',
                'acting_employee_name': 'Проверяющий Автор Авторович',
            },
        )
        self.assertEqual(response.status_code, 302)
        self.version.refresh_from_db()
        self.assertEqual(self.version.status, 'on_review')

    def test_who_returns_to_discussion_tab(self):
        self.client.force_login(self.user)
        next_url = f"{reverse('plans:document_detail', args=[self.document.id])}?tab=discussion"
        response = self.client.post(
            reverse('employees:who'),
            {'full_name': 'Вернувшийся Автор Авторович', 'next': next_url},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, next_url)
        self.assertEqual(self.client.session.get('employee_id'), Employee.objects.get(full_name='Вернувшийся Автор Авторович').pk)

    def test_document_post_without_identity_fields_encodes_next(self):
        from urllib.parse import unquote

        self.client.force_login(self.user)
        response = self.client.post(
            f"{reverse('plans:document_detail', args=[self.document.id])}?tab=discussion",
            {'action': 'discussion', 'message': 'Без полей представления'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('employees:who'), response.url)
        next_value = unquote(response.url.split('next=', 1)[-1])
        self.assertIn('tab=discussion', next_value)

    def test_transition_without_name_keeps_comment(self):
        self.user.groups.add(Group.objects.get(name=Role.REVIEWER.value))
        self.client.force_login(self.user)
        response = self.client.post(
            reverse('plans:transition_status', args=[self.document.id]),
            {
                'target_status': 'on_review',
                'action_comment': 'Комментарий не должен пропасть',
                'acting_employee_name': '',
                'acting_employee_id': '',
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Сначала представьтесь')
        self.assertContains(response, 'Комментарий не должен пропасть')
        self.version.refresh_from_db()
        self.assertEqual(self.version.status, VersionStatus.NEW.value)

    def test_who_error_keeps_entered_name(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse('employees:who'),
            {'full_name': '   ', 'next': '/'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="   "')

    def test_who_next_pointing_at_who_page_does_not_loop(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse('employees:who'),
            {'full_name': 'Без Петли Петрович', 'next': reverse('employees:who')},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')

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

    def test_upload_without_prior_who_saves_name(self):
        if not self._sample.exists():
            self.skipTest('sample PLX not found')
        self.client.force_login(self.user)
        with self._sample.open('rb') as sample:
            response = self.client.post(
                reverse('plans:upload_plx'),
                {
                    'plx_file': sample,
                    'acting_employee_name': 'Загрузчик Без Представления',
                },
            )
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(reverse('employees:who'), response.url)
        version = DocumentVersion.objects.order_by('-created_at').first()
        self.assertIsNotNone(version)
        self.assertEqual(version.created_by_employee.full_name, 'Загрузчик Без Представления')
        self.assertEqual(
            self.client.session.get('employee_id'),
            version.created_by_employee_id,
        )

    def test_upload_without_name_asks_to_introduce(self):
        if not self._sample.exists():
            self.skipTest('sample PLX not found')
        self.client.force_login(self.user)
        with self._sample.open('rb') as sample:
            response = self.client.post(
                reverse('plans:upload_plx'),
                {
                    'plx_file': sample,
                    'acting_employee_name': '',
                    'acting_employee_id': '',
                },
            )
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(reverse('employees:who'), response.url)
        followed = self.client.get(response.url)
        self.assertContains(followed, 'Сначала представьтесь')
        self.assertFalse(Document.objects.exists())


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


class HeaderChatAndPrintedFormTests(TestCase):
    def setUp(self):
        for role in Role:
            Group.objects.get_or_create(name=role.value)
        self.admin = User.objects.create_user(
            username='formadmin', password='x', is_staff=True, is_superuser=True
        )
        self.admin.groups.add(Group.objects.get(name=Role.ADMINISTRATOR.value))
        self.employee = get_or_create_employee(self.admin, 'Денисов Михаил Евгеньевич')
        self.client.force_login(self.admin)
        self.primary = Document.objects.create(document_type='plx', canonical_name='plan_form.plx')
        self.version = DocumentVersion.objects.create(
            document=self.primary, status='new', version_number=1,
            source_filename='plan_form.plx', storage_key='fk1', content_hash='fh1',
        )
        self.primary.current_version = self.version
        self.primary.save(update_fields=['current_version'])

    def _bind_form(self) -> Document:
        companion = Document.objects.create(document_type='printed_form', canonical_name='form.pdf')
        version = DocumentVersion.objects.create(
            document=companion, status='new', version_number=1,
            source_filename='form.pdf', storage_key='form-k1', content_hash='form-h1',
            created_by_user_id=self.admin.id,
        )
        companion.current_version = version
        companion.save(update_fields=['current_version'])
        bind_companion(
            companion=companion, primary=self.primary,
            slot_code='printed_form', target_version=self.version,
        )
        return companion

    def test_header_has_no_home_link(self):
        response = self.client.get(reverse('plans:plan_list'))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '>Главная</a>')
        self.assertContains(response, 'Реестр планов')

    def test_chat_caption_and_mirrored_meta(self):
        other_user = User.objects.create_user(username='otherform', password='x')
        other = get_or_create_employee(other_user, 'Иванов Иван Иванович')
        service = build_document_service()
        service.add_discussion_message(
            version_id=self.version.id,
            author_user_id=other_user.id,
            message='Чужое сообщение',
            author_employee_id=other.pk,
        )
        service.add_discussion_message(
            version_id=self.version.id,
            author_user_id=self.admin.id,
            message='Своё сообщение',
            author_employee_id=self.employee.pk,
        )
        self.client.post(reverse('employees:who'), {'full_name': self.employee.full_name, 'next': '/'})
        response = self.client.get(
            reverse('plans:document_detail', args=[self.primary.id]) + '?tab=discussion'
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Отправить: Ctrl+Enter')
        self.assertContains(response, 'discussion-send-hint')
        self.assertContains(response, 'discussion-send-row')
        html = response.content.decode()
        other_at = html.find('Чужое сообщение')
        mine_at = html.find('Своё сообщение')
        other_meta = html[max(0, other_at - 500):other_at]
        mine_meta = html[max(0, mine_at - 500):mine_at]
        self.assertLess(other_meta.find('редакция №1'), other_meta.find('Иванов Иван Иванович'))
        self.assertLess(mine_meta.find('Денисов Михаил Евгеньевич'), mine_meta.find('редакция №1'))
        self.assertIn('is-mine', mine_meta)

    def test_second_upload_becomes_new_edition(self):
        companion = self._bind_form()
        page = self.client.get(reverse('plans:document_detail', args=[self.primary.id]) + '?tab=companions')
        self.assertContains(page, 'Загрузить новую редакцию')
        self.assertContains(page, 'Удалить')
        self.assertContains(page, 'Загружена')
        companion_page = self.client.get(reverse('plans:document_detail', args=[companion.id]))
        self.assertEqual(companion_page.status_code, 200)
        self.assertNotContains(companion_page, 'Реквизиты плана')
        companions_url = reverse('plans:document_detail', args=[self.primary.id]) + '?tab=companions'
        self.assertContains(companion_page, '← К учебному плану')
        self.assertContains(companion_page, companions_url)
        self.assertContains(
            companion_page,
            reverse('plans:document_detail', args=[self.primary.id]),
        )
        self.assertNotContains(companion_page, 'Все документы этого вида')
        self.assertNotContains(companion_page, 'Относится к:')
        self.assertContains(companion_page, f'>{self.primary.canonical_name}: редакция 1</a>')
        plan_page = self.client.get(reverse('plans:document_detail', args=[self.primary.id]))
        self.assertContains(plan_page, 'Реквизиты плана')
        self.assertNotContains(plan_page, '← К учебному плану')
        response = self.client.post(
            f"{reverse('plans:upload_companion', args=[self.primary.id])}?slot=printed_form&version_id={self.version.id}",
            {'companion_file': SimpleUploadedFile('form2.pdf', b'%PDF-1.4-second', content_type='application/pdf')},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, f"{reverse('plans:document_detail', args=[self.primary.id])}?tab=companions")
        companion.refresh_from_db()
        self.assertEqual(companion.versions.count(), 2)
        self.assertEqual(Document.objects.filter(document_type='printed_form').count(), 1)
        self.assertTrue(
            DocumentRelation.objects.filter(source_document=companion, is_current=True).exists()
        )

    def test_delete_moves_form_to_trash_and_frees_slot(self):
        companion = self._bind_form()
        relation = DocumentRelation.objects.get(source_document=companion, is_current=True)
        confirm = self.client.get(
            reverse('plans:delete_companion', args=[self.primary.id, relation.id])
        )
        self.assertEqual(confirm.status_code, 200)
        self.assertContains(confirm, 'перемещён в корзину')
        response = self.client.post(
            reverse('plans:delete_companion', args=[self.primary.id, relation.id])
        )
        self.assertEqual(response.status_code, 302)
        companion.current_version.refresh_from_db()
        relation.refresh_from_db()
        self.assertEqual(companion.current_version.status, VersionStatus.TRASHED.value)
        self.assertFalse(relation.is_current)

        again = self.client.post(
            f"{reverse('plans:upload_companion', args=[self.primary.id])}?slot=printed_form&version_id={self.version.id}",
            {'companion_file': SimpleUploadedFile('form-new.pdf', b'%PDF-1.4-new', content_type='application/pdf')},
        )
        self.assertEqual(again.status_code, 302)
        self.assertEqual(
            DocumentRelation.objects.filter(target_document=self.primary, is_current=True).count(),
            1,
        )

        service = build_document_service()
        service.transition_version_status(
            version_id=companion.current_version_id,
            actor_user_id=self.admin.id,
            target_status=VersionStatus.NEW,
            action_comment='',
            allow_without_comment=True,
        )
        relation.refresh_from_db()
        self.assertFalse(relation.is_current)
        self.assertFalse(
            DocumentRelation.objects.filter(source_document=companion, is_current=True).exists()
        )

    def test_restore_reattaches_when_slot_free(self):
        companion = self._bind_form()
        relation = DocumentRelation.objects.get(source_document=companion, is_current=True)
        self.client.post(reverse('plans:delete_companion', args=[self.primary.id, relation.id]))
        service = build_document_service()
        service.transition_version_status(
            version_id=companion.current_version_id,
            actor_user_id=self.admin.id,
            target_status=VersionStatus.NEW,
            action_comment='',
            allow_without_comment=True,
        )
        self.assertTrue(
            DocumentRelation.objects.filter(source_document=companion, is_current=True).exists()
        )

    def test_upload_comment_shown_when_explanation_empty(self):
        companion = self._bind_form()
        version = companion.current_version
        version.change_comment = 'тупо тест'
        version.save(update_fields=['change_comment'])
        overview = self.client.get(reverse('plans:document_detail', args=[companion.id]))
        self.assertEqual(overview.status_code, 200)
        self.assertContains(overview, 'тупо тест')
        versions = self.client.get(
            reverse('plans:document_detail', args=[companion.id]) + '?tab=versions'
        )
        self.assertEqual(versions.status_code, 200)
        self.assertContains(versions, 'тупо тест')

    def test_saved_explanation_stays_ahead_of_upload_comment(self):
        companion = self._bind_form()
        version = companion.current_version
        version.change_comment = 'тупо тест'
        version.save(update_fields=['change_comment'])
        companion.explanation = 'Сохранённое пояснение'
        companion.save(update_fields=['explanation'])
        overview = self.client.get(reverse('plans:document_detail', args=[companion.id]))
        self.assertContains(overview, 'Сохранённое пояснение')
        self.assertNotContains(overview, 'тупо тест')
        versions = self.client.get(
            reverse('plans:document_detail', args=[companion.id]) + '?tab=versions'
        )
        self.assertContains(versions, 'тупо тест')
        self.assertNotContains(versions, 'Сохранённое пояснение')
