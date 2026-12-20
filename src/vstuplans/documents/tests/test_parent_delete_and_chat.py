from __future__ import annotations

import os
import tempfile
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.roles import Role
from documents.entities import VersionStatus
from documents.factory import build_document_service
from documents.lifecycle import reset_lifecycle_provider
from documents.models import DiscussionMessage, Document, DocumentKindSlot, DocumentVersion
from documents.relations import bind_companion, unbind_companion
from documents.services import UploadRequest
from employees.services import get_or_create_employee
from plans.document_views import _discussion_day_label

User = get_user_model()


class ParentDeleteAndChatTests(TestCase):
    def setUp(self):
        reset_lifecycle_provider()
        for role in Role:
            Group.objects.get_or_create(name=role.value)
        self.admin = User.objects.create_user(username='chatadmin', password='x')
        self.admin.groups.add(Group.objects.get(name=Role.ADMINISTRATOR.value))
        self.employee = get_or_create_employee(self.admin, 'Иванов Иван Иванович')
        self.service = build_document_service()
        self.primary = Document.objects.create(document_type='plx', canonical_name='plan-chat.plx')
        self.version = DocumentVersion.objects.create(
            document=self.primary,
            status=VersionStatus.NEW.value,
            version_number=1,
            source_filename='plan-chat.plx',
            storage_key='chat-k1',
            content_hash='chat-h1',
            created_by_user_id=self.admin.id,
            created_by_employee=self.employee,
        )
        self.primary.current_version = self.version
        self.primary.save(update_fields=['current_version'])

    def _companion(self) -> Document:
        companion = Document.objects.create(document_type='printed_form', canonical_name='form-chat.pdf')
        version = DocumentVersion.objects.create(
            document=companion,
            status=VersionStatus.NEW.value,
            version_number=1,
            source_filename='form-chat.pdf',
            storage_key='chat-form',
            content_hash='chat-fh',
            created_by_user_id=self.admin.id,
            created_by_employee=self.employee,
        )
        companion.current_version = version
        companion.save(update_fields=['current_version'])
        bind_companion(
            companion=companion,
            primary=self.primary,
            slot_code='printed_form',
            target_version=self.version,
        )
        return companion

    def _trash_primary(self):
        self.service.transition_version_status(
            version_id=self.version.id,
            actor_user_id=self.admin.id,
            target_status=VersionStatus.TRASHED,
            action_comment='',
            allow_without_comment=True,
        )

    def _upload(self, document_id, document_type: str, name: str, body: bytes):
        fd, raw = tempfile.mkstemp(suffix=Path(name).suffix)
        os.write(fd, body)
        os.close(fd)
        path = Path(raw)
        try:
            return self.service.upload_new_version(
                document_id,
                UploadRequest(
                    user_id=self.admin.id,
                    document_type=document_type,
                    file_path=path,
                    source_filename=name,
                    skip_filename_check=True,
                    employee_id=self.employee.pk,
                ),
            )
        finally:
            path.unlink(missing_ok=True)

    def test_trash_and_restore_follow_parent_when_flag_on(self):
        companion = self._companion()
        companion.current_version.status = VersionStatus.APPROVED.value
        companion.current_version.save(update_fields=['status'])
        companion.approved_version = companion.current_version
        companion.save(update_fields=['approved_version'])
        self._trash_primary()
        companion.current_version.refresh_from_db()
        self.assertEqual(companion.current_version.status, VersionStatus.TRASHED.value)

        self.service.transition_version_status(
            version_id=self.version.id,
            actor_user_id=self.admin.id,
            target_status=VersionStatus.NEW,
            action_comment='',
            allow_without_comment=True,
        )
        companion.current_version.refresh_from_db()
        self.assertEqual(companion.current_version.status, VersionStatus.APPROVED.value)

    def test_flag_off_leaves_companion(self):
        DocumentKindSlot.objects.filter(code='printed_form').update(delete_with_parent=False)
        companion = self._companion()
        self._trash_primary()
        companion.current_version.refresh_from_db()
        self.assertEqual(companion.current_version.status, VersionStatus.NEW.value)

    def test_hard_delete_removes_flagged_companion(self):
        companion = self._companion()
        companion_id = companion.id
        self._trash_primary()
        self.service.hard_delete_document(document_id=self.primary.id, actor_user_id=self.admin.id)
        self.assertFalse(Document.objects.filter(pk=companion_id).exists())

    def test_hard_delete_without_checkbox_keeps_companion(self):
        companion = self._companion()
        self._trash_primary()
        self.service.hard_delete_document(
            document_id=self.primary.id,
            actor_user_id=self.admin.id,
            delete_dependents=False,
        )
        self.assertTrue(Document.objects.filter(pk=companion.id).exists())

    def test_hard_delete_confirm_checkbox_checked(self):
        self._companion()
        self._trash_primary()
        self.client.force_login(self.admin)
        response = self.client.get(reverse('plans:hard_delete_document', args=[self.primary.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="delete_dependents" value="1" checked')

    def test_purge_removes_flagged_companion(self):
        companion = self._companion()
        companion_id = companion.id
        self._trash_primary()
        old = timezone.now() - timedelta(days=400)
        DocumentVersion.objects.filter(document_id__in=[self.primary.id, companion_id]).update(updated_at=old)
        call_command('purge_trashed', stdout=StringIO())
        self.assertFalse(Document.objects.filter(pk=self.primary.id).exists())
        self.assertFalse(Document.objects.filter(pk=companion_id).exists())

    def test_upload_keeps_old_messages_and_adds_system_line(self):
        self.service.add_discussion_message(
            version_id=self.version.id,
            author_user_id=self.admin.id,
            message='Старое сообщение',
            author_employee_id=self.employee.pk,
        )
        companion = self._companion()
        self._upload(companion.id, 'printed_form', 'form-chat-2.pdf', b'new-printed')
        texts = list(
            DiscussionMessage.objects.filter(thread__document=self.primary).values_list('message', flat=True)
        )
        self.assertIn('Старое сообщение', texts)
        self.assertTrue(any('загрузил «Печатная форма», редакция №2' in text for text in texts))
        latest = DiscussionMessage.objects.filter(thread__document=self.primary, is_system=False).get()
        self.assertEqual(latest.about_version_id, self.version.id)

    def test_new_primary_edition_keeps_thread(self):
        uploaded = self._upload_new_generic()
        self.service.add_discussion_message(
            version_id=uploaded.version_id,
            author_user_id=self.admin.id,
            message='До новой редакции',
            author_employee_id=self.employee.pk,
        )
        second = self._upload(uploaded.document_id, 'generic', 'note-2.txt', b'second')
        texts = list(
            DiscussionMessage.objects.filter(thread__document_id=uploaded.document_id)
            .order_by('created_at')
            .values_list('message', 'about_version_id', 'is_system')
        )
        self.assertIn(('До новой редакции', uploaded.version_id, False), texts)
        self.assertTrue(any(text.startswith('Иванов Иван Иванович загрузил редакцию №2') for text, _vid, system in texts if system))
        saved = DiscussionMessage.objects.get(message='До новой редакции')
        self.assertEqual(saved.about_version_id, uploaded.version_id)
        self.service.add_discussion_message(
            version_id=second.version_id,
            author_user_id=self.admin.id,
            message='После новой редакции',
            author_employee_id=self.employee.pk,
        )
        fresh = DiscussionMessage.objects.get(message='После новой редакции')
        self.assertEqual(fresh.about_version_id, second.version_id)

    def _upload_new_generic(self):
        fd, raw = tempfile.mkstemp(suffix='.txt')
        os.write(fd, b'first')
        os.close(fd)
        path = Path(raw)
        try:
            return self.service.upload_new_document(
                UploadRequest(
                    user_id=self.admin.id,
                    document_type='generic',
                    file_path=path,
                    source_filename='note-1.txt',
                    employee_id=self.employee.pk,
                )
            )
        finally:
            path.unlink(missing_ok=True)

    def test_prune_keeps_version_row_and_message_link(self):
        companion = self._companion()
        first = companion.current_version
        self.service.add_discussion_message(
            version_id=self.version.id,
            author_user_id=self.admin.id,
            message='Про форму',
            author_employee_id=self.employee.pk,
        )
        DiscussionMessage.objects.filter(message='Про форму').update(about_version=first)
        self._upload(companion.id, 'printed_form', 'form-chat-2.pdf', b'prune-printed')
        first.refresh_from_db()
        self.assertEqual(first.storage_key, '')
        self.assertTrue(DocumentVersion.objects.filter(pk=first.id).exists())
        linked = DiscussionMessage.objects.get(message='Про форму')
        self.assertEqual(linked.about_version_id, first.id)

        self.client.force_login(self.admin)
        page = self.client.get(reverse('plans:document_detail', args=[companion.id]) + '?tab=versions')
        self.assertContains(page, 'Файл не хранится')
        missing = self.client.get(reverse('plans:download_version', args=[companion.id, first.id]))
        self.assertEqual(missing.status_code, 404)

    def test_bound_companion_discussion_tab_hidden(self):
        companion = self._companion()
        self.client.force_login(self.admin)
        response = self.client.get(reverse('plans:document_detail', args=[companion.id]))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '?tab=discussion')

    def test_orphan_companion_discussion_tab_returns(self):
        companion = self._companion()
        relation = companion.relations_as_companion.get(is_current=True)
        self.service.add_discussion_message(
            version_id=companion.current_version_id,
            author_user_id=self.admin.id,
            message='Сообщение сироты',
            author_employee_id=self.employee.pk,
        )
        unbind_companion(relation)
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse('plans:document_detail', args=[companion.id]) + '?tab=discussion'
        )
        self.assertContains(response, '?tab=discussion')
        self.assertContains(response, 'Сообщение сироты')

    def test_discussion_marks_own_message(self):
        other_user = User.objects.create_user(username='other', password='x')
        other = get_or_create_employee(other_user, 'Петров Пётр Петрович')
        self.service.add_discussion_message(
            version_id=self.version.id,
            author_user_id=self.admin.id,
            message='Моё сообщение',
            author_employee_id=self.employee.pk,
        )
        self.service.add_discussion_message(
            version_id=self.version.id,
            author_user_id=other_user.id,
            message='Чужое сообщение',
            author_employee_id=other.pk,
        )
        old = DiscussionMessage.objects.get(message='Моё сообщение')
        DiscussionMessage.objects.filter(pk=old.pk).update(
            created_at=timezone.make_aware(datetime(2025, 6, 12, 10, 0))
        )
        self.client.force_login(self.admin)
        posted = self.client.post(reverse('employees:who'), {'full_name': self.employee.full_name, 'next': '/'})
        self.assertEqual(posted.status_code, 302)
        response = self.client.get(
            reverse('plans:document_detail', args=[self.primary.id]) + '?tab=discussion'
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('is-mine', html)
        self.assertIn('Иванов Иван Иванович', html)
        self.assertIn('Петров Пётр Петрович', html)
        self.assertIn('discussion-feed', html)
        self.assertIn('12 июня 2025', html)
        self.assertIn('редакция №1', html)
        mine_at = html.find('Моё сообщение')
        other_at = html.find('Чужое сообщение')
        self.assertGreater(mine_at, 0)
        self.assertGreater(other_at, 0)
        self.assertIn('is-mine', html[max(0, mine_at - 400):mine_at])
        self.assertNotIn('is-mine', html[max(0, other_at - 400):other_at])

    def test_day_label_omits_current_year(self):
        now = timezone.localtime()
        label = _discussion_day_label(now)
        self.assertNotIn(str(now.year), label)
        past = timezone.make_aware(datetime(now.year - 1, 6, 12, 9, 0))
        self.assertIn(str(now.year - 1), _discussion_day_label(past))
