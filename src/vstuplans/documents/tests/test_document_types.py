from __future__ import annotations

import os
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings

from accounts.roles import Role
from documents.document_types import (
    build_metadata_extractor,
    get_spec,
    is_known,
    label_for,
    label_plural_for,
    list_specs,
)
from documents.entities import VersionStatus
from documents.factory import build_document_service
from documents.models import Document, DocumentVersion
from documents.services import DomainValidationError, UploadRequest


User = get_user_model()

MEMO_TYPE = {
    'code': 'memo',
    'label': 'Служебная записка',
    'file_extensions': ['.txt'],
    'naming_strategy': 'filename',
    'metadata_extractor': None,
}


class DocumentTypeRegistryTests(TestCase):
    def test_default_registry_keeps_plx_and_generic(self):
        codes = [spec.code for spec in list_specs()]
        self.assertEqual(codes, ['plx', 'printed_form', 'generic'])
        self.assertEqual(get_spec('plx').naming_strategy, 'plx')
        self.assertEqual(get_spec('plx').metadata_extractor, 'plx')
        self.assertEqual(len(get_spec('plx').companions), 1)
        self.assertEqual(get_spec('plx').companions[0].code, 'printed_form')
        self.assertEqual(get_spec('printed_form').file_extensions, ('.pdf', '.xlsx'))
        self.assertIsNotNone(get_spec('printed_form').lifecycle)
        self.assertEqual(get_spec('generic').naming_strategy, 'filename')
        self.assertIsNone(get_spec('generic').metadata_extractor)
        self.assertEqual(label_for('plx'), 'Учебный план (PLX)')
        self.assertEqual(label_for('printed_form'), 'Печатная форма')
        self.assertEqual(label_plural_for('printed_form'), 'Печатные формы')
        self.assertEqual(get_spec('plx').label_plural, 'Учебные планы')

    def test_unknown_type_is_rejected(self):
        self.assertFalse(is_known('memo'))
        service = build_document_service()
        with self.assertRaises(DomainValidationError) as caught:
            service._resolve_naming_strategy('memo')
        self.assertIn('memo', str(caught.exception))

    def test_model_rejects_unknown_type(self):
        document = Document(canonical_name='x', document_type='no-such-type')
        with self.assertRaises(ValidationError):
            document.full_clean()

    def test_configured_kind_uploads_without_extractor(self):
        for role in Role:
            Group.objects.get_or_create(name=role.value)
        user = User.objects.create_user(username='uploader', password='x')
        user.groups.add(Group.objects.get(name=Role.ADMINISTRATOR.value))

        fd, name = tempfile.mkstemp(suffix='.txt')
        os.write(fd, b'memo body')
        os.close(fd)
        path = Path(name)
        from documents.models import DocumentKind

        DocumentKind.objects.create(
            code='memo',
            label='Служебная записка',
            file_extensions=['.txt'],
            naming_strategy='filename',
        )
        try:
            self.assertTrue(is_known('memo'))
            self.assertIsNone(build_metadata_extractor('memo'))
            service = build_document_service()
            result = service.upload_new_document(
                UploadRequest(
                    user_id=user.id,
                    document_type='memo',
                    file_path=path,
                    source_filename='Memo.TXT',
                )
            )
            document = Document.objects.get(pk=result.document_id)
            version = DocumentVersion.objects.get(pk=result.version_id)
            self.assertEqual(document.document_type, 'memo')
            self.assertEqual(document.get_document_type_display(), 'Служебная записка')
            self.assertEqual(document.canonical_name, 'memo.txt')
            self.assertEqual(version.status, VersionStatus.NEW.value)
            self.assertEqual(version.extracted_metadata, {})
        finally:
            path.unlink(missing_ok=True)

    def test_settings_registry_used_when_kinds_table_is_empty(self):
        from documents.models import DocumentKind

        DocumentKind.objects.all().delete()
        configured = [*settings.DOCUMENT_TYPES, MEMO_TYPE]
        with override_settings(DOCUMENT_TYPES=configured):
            self.assertTrue(is_known('memo'))
            self.assertEqual(label_for('plx'), 'Учебный план (PLX)')

    def test_slot_from_database_is_visible(self):
        from documents.document_types import companion_slots_for
        from documents.models import DocumentKind, DocumentKindSlot

        parent = DocumentKind.objects.get(code='generic')
        DocumentKind.objects.create(
            code='note',
            label='Записка',
            naming_strategy='filename',
        )
        DocumentKindSlot.objects.create(
            parent=parent,
            code='note',
            anchor='document',
            cardinality='0..n',
        )
        slots = companion_slots_for('generic')
        self.assertEqual([slot.code for slot in slots], ['note'])

    def test_admin_kind_list_shows_russian_columns(self):
        admin_user = User.objects.create_superuser(username='kindadmin', password='x', email='a@b.c')
        self.client.force_login(admin_user)
        response = self.client.get('/admin/documents/documentkind/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Сколько редакций хранить')
        self.assertContains(response, 'Печатная форма')
        profile = self.client.get('/admin/documents/documentlifecycleprofile/')
        self.assertEqual(profile.status_code, 200)
        change = self.client.get(
            f"/admin/documents/documentlifecycleprofile/{__import__('documents.models', fromlist=['DocumentLifecycleProfile']).DocumentLifecycleProfile.objects.get(document_type='printed_form').pk}/change/"
        )
        self.assertEqual(change.status_code, 200)
        self.assertContains(change, 'Рецензент (учебный отдел)')
        self.assertContains(change, 'Утвердить')
