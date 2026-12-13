from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from accounts.roles import Role
from documents.entities import VersionStatus
from documents.factory import build_document_service
from documents.lifecycle import get_lifecycle_profile
from documents.models import (
    Document,
    DocumentLifecycleProfile,
    DocumentLifecycleStatus,
    DocumentVersion,
    FixRequest,
    FixRequestStatus,
    WorkflowTransition,
)
from documents.services import DomainValidationError
from notifications.models import UserNotification
from notifications.services import notify_transition


class LifecycleProfileTests(TestCase):
    def test_admin_label_is_used_without_restart(self):
        profile = DocumentLifecycleProfile.objects.get(document_type='plx')
        DocumentLifecycleStatus.objects.filter(profile=profile, code='approved').update(label='Принят')
        self.assertEqual(get_lifecycle_profile('plx').status_label('approved'), 'Принят')


class WorkflowNotificationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        for role in Role:
            Group.objects.get_or_create(name=role.value)
        self.developer = User.objects.create_user(username='developer', password='x')
        self.reviewer = User.objects.create_user(username='reviewer', password='x')
        self.developer.groups.add(Group.objects.get(name=Role.CURRICULUM_DEVELOPER.value))
        self.reviewer.groups.add(Group.objects.get(name=Role.REVIEWER.value))
        self.document = Document.objects.create(document_type='plx', canonical_name='План')
        self.version = DocumentVersion.objects.create(
            document=self.document,
            status='on_review',
            version_number=1,
            source_filename='plan.plx',
            storage_key='documents/x/y.plx',
            content_hash='hash',
            created_by_user_id=self.developer.id,
        )
        self.document.current_version = self.version
        self.document.save(update_fields=['current_version'])

    def _request_fix(self):
        transition = WorkflowTransition.objects.create(
            document_version=self.version,
            from_status='on_review',
            to_status='needs_fix',
            action='request_fix',
            action_comment='Исправьте часы',
            actor_id=self.reviewer.id,
        )
        FixRequest.objects.create(
            document=self.document,
            source_version=self.version,
            requester_id=self.reviewer.id,
            comment='Исправьте часы',
        )
        notify_transition(
            document_id=self.document.id,
            version_id=self.version.id,
            transition_id=transition.id,
            actor_user_id=self.reviewer.id,
        )
        return transition

    def test_fix_request_notifies_uploader_not_actor(self):
        self._request_fix()
        self.assertTrue(UserNotification.objects.filter(recipient=self.developer).exists())
        self.assertFalse(UserNotification.objects.filter(recipient=self.reviewer).exists())

    def test_same_revision_resubmit_requires_explanation(self):
        self.version.status = 'needs_fix'
        self.version.save(update_fields=['status'])
        service = build_document_service()
        with self.assertRaises(DomainValidationError):
            service.transition_version_status(
                version_id=self.version.id,
                actor_user_id=self.developer.id,
                target_status=VersionStatus.ON_REVIEW,
                action_comment='',
                allow_without_comment=False,
            )

    def test_same_revision_resubmit_with_allow_without_comment_checkbox(self):
        self.version.status = 'needs_fix'
        self.version.save(update_fields=['status'])
        service = build_document_service()
        service.transition_version_status(
            version_id=self.version.id,
            actor_user_id=self.developer.id,
            target_status=VersionStatus.ON_REVIEW,
            action_comment='',
            allow_without_comment=True,
        )
        self.version.refresh_from_db()
        self.assertEqual(self.version.status, 'on_review')

    def test_corrected_version_notifies_requester_on_submit(self):
        self._request_fix()
        corrected = DocumentVersion.objects.create(
            document=self.document,
            status='new',
            version_number=2,
            source_filename='plan-v2.plx',
            storage_key='documents/x/z.plx',
            content_hash='hash-2',
            created_by_user_id=self.developer.id,
        )
        FixRequest.objects.filter(status=FixRequestStatus.OPEN).update(response_version=corrected)
        transition = WorkflowTransition.objects.create(
            document_version=corrected,
            from_status='new',
            to_status='on_review',
            action='submit',
            actor_id=self.developer.id,
        )
        notify_transition(
            document_id=self.document.id,
            version_id=corrected.id,
            transition_id=transition.id,
            actor_user_id=self.developer.id,
        )
        self.assertTrue(UserNotification.objects.filter(recipient=self.reviewer, body='').exists() or UserNotification.objects.filter(recipient=self.reviewer).count() >= 1)
        self.assertEqual(UserNotification.objects.filter(recipient=self.developer).count(), 1)
