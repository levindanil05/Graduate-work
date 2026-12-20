from __future__ import annotations

import os
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from accounts.roles import Role
from documents.entities import VersionStatus
from documents.factory import build_document_service
from documents.lifecycle import keep_versions_for, reset_lifecycle_provider
from documents.models import DocumentLifecycleProfile, DocumentVersion
from documents.services import UploadRequest

User = get_user_model()


class KeepVersionsTests(TestCase):
    def setUp(self):
        reset_lifecycle_provider()
        for role in Role:
            Group.objects.get_or_create(name=role.value)
        self.admin = User.objects.create_user(username='keeper', password='x')
        self.admin.groups.add(Group.objects.get(name=Role.ADMINISTRATOR.value))
        self.service = build_document_service()

    def _upload(self, document_type: str, name: str, body: bytes, document_id=None):
        fd, raw = tempfile.mkstemp(suffix=Path(name).suffix)
        os.write(fd, body)
        os.close(fd)
        path = Path(raw)
        try:
            request = UploadRequest(
                user_id=self.admin.id,
                document_type=document_type,
                file_path=path,
                source_filename=name,
                skip_filename_check=True,
            )
            if document_id is None:
                return self.service.upload_new_document(request)
            return self.service.upload_new_version(document_id, request)
        finally:
            path.unlink(missing_ok=True)

    def test_defaults_plan_unlimited_printed_form_one(self):
        self.assertEqual(keep_versions_for('plx'), 0)
        self.assertEqual(keep_versions_for('generic'), 0)
        self.assertEqual(keep_versions_for('printed_form'), 1)
        self.assertEqual(
            DocumentLifecycleProfile.objects.get(document_type='printed_form').keep_versions,
            1,
        )

    def test_printed_form_keeps_only_latest_draft(self):
        first = self._upload('printed_form', 'form-a.pdf', b'first-form')
        self._upload('printed_form', 'form-b.pdf', b'second-form', document_id=first.document_id)
        versions = list(DocumentVersion.objects.filter(document_id=first.document_id))
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0].id, DocumentVersion.objects.get(document_id=first.document_id).id)
        self.assertEqual(
            DocumentVersion.objects.filter(document_id=first.document_id).count(),
            1,
        )

    def test_approved_printed_form_is_kept_beside_new_draft(self):
        first = self._upload('printed_form', 'form-a.pdf', b'approved-form')
        self.service.transition_version_status(
            version_id=first.version_id,
            actor_user_id=self.admin.id,
            target_status=VersionStatus.APPROVED,
            action_comment='',
            allow_without_comment=True,
        )
        second = self._upload('printed_form', 'form-b.pdf', b'new-draft', document_id=first.document_id)
        ids = set(
            DocumentVersion.objects.filter(document_id=first.document_id).values_list('id', flat=True)
        )
        self.assertEqual(ids, {first.version_id, second.version_id})

    def test_plan_keeps_history_by_default(self):
        import shutil

        sample_a = (
            Path(__file__).resolve().parents[4]
            / 'userfiles'
            / 'ХТФ'
            / 'ПЭБЖ'
            / 'Ucheb_plan_18.03.02_P_OOS_O_NOR_HTF_PEBG_2021.plx'
        )
        sample_b = sample_a.with_name('Ucheb_plan_18.03.02_P_OOS_O_NOR_HTF_PEBG_2022.plx')
        paths = []
        try:
            for sample in (sample_a, sample_b):
                fd, raw = tempfile.mkstemp(suffix='.plx')
                os.close(fd)
                tmp = Path(raw)
                shutil.copy2(sample, tmp)
                paths.append(tmp)
            first = self.service.upload_new_document(
                UploadRequest(
                    user_id=self.admin.id,
                    document_type='plx',
                    file_path=paths[0],
                    source_filename='plan_v1.plx',
                )
            )
            self.service.upload_new_version(
                first.document_id,
                UploadRequest(
                    user_id=self.admin.id,
                    document_type='plx',
                    file_path=paths[1],
                    source_filename='plan_v2.plx',
                    skip_filename_check=True,
                ),
            )
            self.assertEqual(
                DocumentVersion.objects.filter(document_id=first.document_id).count(),
                2,
            )
        finally:
            for path in paths:
                path.unlink(missing_ok=True)

    def test_zero_limit_keeps_history(self):
        DocumentLifecycleProfile.objects.filter(document_type='printed_form').update(keep_versions=0)
        first = self._upload('printed_form', 'form-a.pdf', b'history-a')
        self._upload('printed_form', 'form-b.pdf', b'history-b', document_id=first.document_id)
        self.assertEqual(
            DocumentVersion.objects.filter(document_id=first.document_id).count(),
            2,
        )
