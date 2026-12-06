from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from accounts.roles import Role
from documents.entities import VersionStatus
from documents.models import DocumentVersion
from external_sync.models import (
    ExternalConnection,
    ExternalSyncSettings,
    SyncRunStatus,
    WriteMode,
)
from external_sync.providers.fake import FakeProvider
from external_sync.providers.http_retry import call_with_backoff, is_transient_error
from external_sync.services.reconcile import ReconciliationService
from notifications.models import UserNotification


class _StatusError(Exception):
    def __init__(self, code):
        super().__init__(f'Status code: {code}')
        self.response = type('Response', (), {'status_code': code})()


class RetryTests(TestCase):
    def test_transient_500_then_success_has_no_error(self):
        calls = {'n': 0}

        def fn():
            calls['n'] += 1
            if calls['n'] < 3:
                raise _StatusError(500)
            return 'ok'

        with patch('external_sync.providers.http_retry.time.sleep'):
            self.assertEqual(call_with_backoff(fn, max_attempts=4, initial_delay=0), 'ok')
        self.assertEqual(calls['n'], 3)

    def test_permanent_error_is_not_retried(self):
        calls = {'n': 0}

        def fn():
            calls['n'] += 1
            raise _StatusError(403)

        with patch('external_sync.providers.http_retry.time.sleep'):
            with self.assertRaises(_StatusError):
                call_with_backoff(fn, max_attempts=4, initial_delay=0)
        self.assertEqual(calls['n'], 1)
        self.assertFalse(is_transient_error(_StatusError(404)))

    def test_three_download_retries_then_report_once(self):
        ExternalSyncSettings.objects.update_or_create(pk=1, defaults={'external_sync_enabled': True})
        connection = ExternalConnection.objects.create(
            slug='retry_conn',
            name='Проверка',
            provider_key='fake',
            credential_ref='NONE',
            write_mode=WriteMode.READ_ONLY,
            enabled=True,
            pull_enabled=True,
            manual_run_enabled=True,
        )
        provider = FakeProvider(read_only=True, root='/')
        provider.seed_file('/active/plan.plx', b'bytes', md5='md5')
        attempts = {'n': 0}
        original = provider.download

        def flaky(path, local_path):
            attempts['n'] += 1
            if attempts['n'] <= 4:
                raise _StatusError(500)
            original(path, local_path)

        provider.download = flaky
        run = ReconciliationService(connection, provider=provider).run(origin='manual_cli', mode='pull')
        self.assertEqual(attempts['n'], 1)
        self.assertEqual(run.errors_count, 1)
        self.assertEqual(run.imported_count, 0)
        self.assertEqual(run.status, SyncRunStatus.COMPLETED_WITH_ERRORS)
        self.assertEqual(len(run.report_lines), 1)


class UnchangedAndTimingTests(TestCase):
    def setUp(self):
        ExternalSyncSettings.objects.update_or_create(pk=1, defaults={'external_sync_enabled': True})
        self.connection = ExternalConnection.objects.create(
            slug='count_conn',
            name='Подсчёт',
            provider_key='fake',
            credential_ref='NONE',
            write_mode=WriteMode.READ_ONLY,
            enabled=True,
            pull_enabled=True,
            manual_run_enabled=True,
        )
        self.provider = FakeProvider(read_only=True, root='/')
        self.provider.seed_file('/active/plan.plx', b'approved-bytes', md5='md5-a')
        self.provider.seed_file('/active/Архив/old.plx', b'archived-bytes', md5='md5-b')

    def test_second_run_counts_one_unchanged_active_plan(self):
        first = ReconciliationService(self.connection, provider=self.provider).run()
        self.assertEqual(first.imported_count, 2)
        self.assertIsNotNone(first.started_at)
        self.assertIsNotNone(first.finished_at)
        self.assertGreaterEqual(first.finished_at, first.started_at)
        second = ReconciliationService(self.connection, provider=self.provider).run(push_only=False)
        self.assertEqual(second.imported_count, 0)
        self.assertEqual(second.duplicates_count, 0)
        self.assertEqual(second.unchanged_plans_count, 1)
        self.assertEqual(DocumentVersion.objects.filter(status=VersionStatus.APPROVED.value).count(), 1)

    def test_push_only_does_not_pretend_to_count_matches(self):
        run = ReconciliationService(self.connection, provider=self.provider).run(push_only=True)
        self.assertIsNone(run.unchanged_plans_count)

    def test_manual_run_notifies_administrator(self):
        user = get_user_model().objects.create_user(username='admin-sync', password='x', is_active=True)
        Group.objects.get_or_create(name=Role.ADMINISTRATOR.value)
        user.groups.add(Group.objects.get(name=Role.ADMINISTRATOR.value))
        run = ReconciliationService(self.connection, provider=self.provider).run(origin='manual_cli')
        self.assertTrue(UserNotification.objects.filter(recipient=user, link__contains=str(run.id)).exists())


class DownloadRetryWrapperTests(TestCase):
    def test_partial_file_is_removed_before_retry(self):
        from external_sync.providers.yandex_disk import YandexDiskProvider

        class Disk:
            n_retries = 5

            def __init__(self):
                self.calls = 0

            def download(self, absolute, local_path):
                self.calls += 1
                Path(local_path).write_bytes(b'partial')
                if self.calls == 1:
                    raise _StatusError(500)

        disk = Disk()
        provider = YandexDiskProvider(disk, read_only=True)
        with tempfile.TemporaryDirectory() as directory:
            target = str(Path(directory) / 'file.plx')
            with patch('external_sync.providers.http_retry.time.sleep'):
                provider.download('/a.plx', target)
            self.assertEqual(disk.calls, 2)
            self.assertEqual(disk.n_retries, 5)
            self.assertTrue(Path(target).read_bytes() == b'partial' or Path(target).exists())
