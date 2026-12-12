from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase

from documents.models import Document, DocumentVersion, FixRequest, WorkflowTransition
from employees.services import get_or_create_employee

from .services import describe_participants

User = get_user_model()


class DescribeParticipantsTests(TestCase):
    def setUp(self):
        self.account = User.objects.create_user(username='ucheb_otdel', password='x')
        self.ivanov = get_or_create_employee(self.account, 'Иванов Иван Иванович')
        self.petrov = get_or_create_employee(self.account, 'Петров Петр Петрович')
        self.document = Document.objects.create(
            document_type='plx',
            canonical_name='plan_participants.plx',
        )
        self.version = DocumentVersion.objects.create(
            document=self.document,
            status='on_review',
            version_number=1,
            source_filename='plan_participants.plx',
            storage_key='',
            content_hash='hash-participants',
            created_by_user_id=self.account.id,
            created_by_employee=self.ivanov,
        )
        self.document.current_version = self.version
        self.document.save(update_fields=['current_version'])

    def test_only_last_performer_per_operation(self):
        # Операция выполнена дважды разными сотрудниками — остаётся
        # только последний исполнитель, дублей в списке нет.
        WorkflowTransition.objects.create(
            document_version=self.version,
            from_status='new',
            to_status='on_review',
            action='approve',
            actor_id=self.account.id,
            actor_employee=self.petrov,
        )
        WorkflowTransition.objects.create(
            document_version=self.version,
            from_status='on_review',
            to_status='approved',
            action='approve',
            actor_id=self.account.id,
            actor_employee=self.ivanov,
        )
        FixRequest.objects.create(
            document=self.document,
            source_version=self.version,
            requester_id=self.account.id,
            requester_employee=self.petrov,
            comment='Первая доработка',
        )
        FixRequest.objects.create(
            document=self.document,
            source_version=self.version,
            requester_id=self.account.id,
            requester_employee=self.ivanov,
            comment='Вторая доработка',
        )

        rows = describe_participants(self.document)

        self.assertEqual(
            [(row['role'], row['name']) for row in rows],
            [
                ('Загрузил редакцию', 'Иванов Иван Иванович'),
                ('Отправил на доработку', 'Иванов Иван Иванович'),
                ('Проверил', 'Иванов Иван Иванович'),
            ],
        )

    def test_participants_are_employees_not_accounts(self):
        # Один и тот же сотрудник «проверил» дважды — одна строка;
        # submit проверкой не считается.
        for action in ('approve', 'agree', 'submit'):
            WorkflowTransition.objects.create(
                document_version=self.version,
                from_status='new',
                to_status='on_review',
                action=action,
                actor_id=self.account.id,
                actor_employee=self.petrov,
            )
        WorkflowTransition.objects.create(
            document_version=self.version,
            from_status='new',
            to_status='on_review',
            action='submit',
            actor_id=self.account.id,
            actor_employee=self.ivanov,
        )
        FixRequest.objects.create(
            document=self.document,
            source_version=self.version,
            requester_id=self.account.id,
            requester_employee=self.petrov,
            comment='Доработка нужна',
        )

        rows = describe_participants(self.document)

        self.assertEqual(
            rows,
            [
                {
                    'role': 'Загрузил редакцию',
                    'name': 'Иванов Иван Иванович',
                    'account_label': 'ucheb_otdel',
                },
                {
                    'role': 'Отправил на доработку',
                    'name': 'Петров Петр Петрович',
                    'account_label': 'ucheb_otdel',
                },
                {
                    'role': 'Проверил',
                    'name': 'Петров Петр Петрович',
                    'account_label': 'ucheb_otdel',
                },
            ],
        )

    def test_fallback_to_account_user_without_employee(self):
        other = User.objects.create_user(username='admin2', password='x')
        document = Document.objects.create(
            document_type='plx',
            canonical_name='plan_fallback.plx',
        )
        version = DocumentVersion.objects.create(
            document=document,
            status='new',
            version_number=1,
            source_filename='plan_fallback.plx',
            storage_key='',
            content_hash='hash-fallback',
            created_by_user_id=other.id,
        )
        document.current_version = version
        document.save(update_fields=['current_version'])

        self.assertEqual(
            describe_participants(document),
            [{'role': 'Загрузил редакцию', 'name': 'admin2', 'account_label': ''}],
        )
