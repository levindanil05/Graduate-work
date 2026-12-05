from __future__ import annotations

from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from documents.factory import build_document_service
from documents.models import DocumentVersion
from documents.services import DomainValidationError, SYNC_ACTOR_USER_ID


class Command(BaseCommand):
    help = (
        'Принудительно пересчитывает extracted_metadata редакций PLX '
        'из файла в хранилище (без новой редакции и без смены имени).'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--document-id',
            type=str,
            default='',
            help='Ограничить одним документом (UUID)',
        )
        parser.add_argument(
            '--only-empty',
            action='store_true',
            help='Только редакции с пустыми реквизитами',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Только показать, какие редакции будут обработаны',
        )
        parser.add_argument(
            '--mark-invalid',
            action='store_true',
            help='При ошибке парсинга перевести редакцию в статус «Некорректный»',
        )

    def handle(self, *args, **options):
        qs = (
            DocumentVersion.objects.filter(
                document__document_type='plx',
            )
            .exclude(storage_key='')
            .select_related('document')
            .order_by('document_id', 'version_number')
        )

        document_id = (options.get('document_id') or '').strip()
        if document_id:
            try:
                doc_uuid = UUID(document_id)
            except ValueError as exc:
                raise CommandError(f'Некорректный --document-id: {document_id}') from exc
            qs = qs.filter(document_id=doc_uuid)

        versions = list(qs)
        if options['only_empty']:
            candidates = [v for v in versions if not v.extracted_metadata]
        else:
            candidates = versions

        dry_run = options['dry_run']
        mark_invalid = options['mark_invalid']
        service = build_document_service()

        ok = 0
        failed = 0
        for version in candidates:
            label = (
                f'{version.document_id} v{version.version_number} '
                f'({version.document.canonical_name})'
            )
            if dry_run:
                self.stdout.write(f'[dry-run] {label}')
                ok += 1
                continue
            try:
                service.reextract_version_metadata(
                    version_id=version.id,
                    actor_user_id=SYNC_ACTOR_USER_ID,
                    mark_invalid=mark_invalid,
                )
                self.stdout.write(self.style.SUCCESS(f'OK {label}'))
                ok += 1
            except DomainValidationError as exc:
                self.stderr.write(f'Ошибка {label}: {exc}')
                failed += 1
            except Exception as exc:  # noqa: BLE001
                self.stderr.write(f'Ошибка {label}: {exc}')
                failed += 1

        total = ok + failed
        if total == 0:
            self.stdout.write('Нет редакций PLX для пересчёта.')
            return

        verb = 'Найдено' if dry_run else 'Обработано'
        self.stdout.write(
            self.style.SUCCESS(
                f'{verb}: {ok}' + (f', ошибок: {failed}' if failed else '')
            )
        )
