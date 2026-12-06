from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from accounts.decorators import sync_required
from external_sync.models import (
    ExternalConnection,
    ExternalSyncSettings,
    SyncRun,
    SyncRunOrigin,
    SyncRunStatus,
)
from external_sync.services.queue_mode import encode_queue_idempotency_key
from external_sync.services.diagnostics import VERDICT_LABELS, run_connection_diagnostics


@login_required
def plan_add(request):
    """Добавление нового плана (через админку documents)."""
    return redirect('admin:documents_document_changelist')


EXPECTED_CREDENTIALS = {
    'uo_readonly': 'YANDEX_DISK_UO_READONLY_TOKEN',
    'mike_rw': 'YANDEX_DISK_MIKE_RW_TOKEN',
}


def _credential_warnings(connections):
    warnings = []
    for connection in connections:
        expected = EXPECTED_CREDENTIALS.get(connection.slug)
        if expected and connection.credential_ref != expected:
            warnings.append(
                f'«{connection.name}» использует ссылку на секрет {connection.credential_ref}, '
                f'ожидается {expected}.'
            )
    return warnings


def _selected_connection(request, connections):
    if request.method == 'POST':
        slug = (request.POST.get('connection') or '').strip()
        return connections.filter(slug=slug).first(), slug
    slug = (request.GET.get('connection') or '').strip()
    if slug:
        return connections.filter(slug=slug).first(), slug
    incoming = connections.filter(enabled=True, pull_enabled=True)
    if incoming.count() == 1:
        connection = incoming.first()
        return connection, connection.slug
    return None, ''


@sync_required
@require_http_methods(['GET', 'POST'])
def external_sync_dashboard(request):
    connections = ExternalConnection.objects.order_by('slug')
    settings = ExternalSyncSettings.get_solo()
    selected, selected_slug = _selected_connection(request, connections)
    last_run = None
    if selected:
        last_run = SyncRun.objects.filter(connection=selected).order_by('-created_at').first()

    if request.method == 'POST':
        if selected is None:
            messages.error(request, 'Выберите подключение. Запуск без явного выбора отменён.')
            return redirect(request.path)
        mode = request.POST.get('mode', 'full')
        if mode not in {'full', 'pull', 'push'}:
            messages.error(request, 'Неизвестный режим синхронизации.')
            return redirect(f'{request.path}?connection={selected.slug}')
        if mode in {'push', 'full'} and selected.write_mode != 'read_write':
            messages.error(request, 'Это подключение не позволяет отправку изменений.')
            return redirect(f'{request.path}?connection={selected.slug}')
        sync_run = SyncRun.objects.create(
            connection=selected,
            status=SyncRunStatus.QUEUED,
            idempotency_key=encode_queue_idempotency_key(mode),
            origin=SyncRunOrigin.MANUAL_UI,
            mode=mode,
            connection_slug=selected.slug,
            connection_name=selected.name,
        )
        messages.success(request, 'Синхронизация поставлена в очередь. Обработка идёт в фоне.')
        return redirect('plans:sync_run_detail', run_id=sync_run.id)

    return render(
        request,
        'plans/external_sync_dashboard.html',
        {
            'connections': connections,
            'selected_connection': selected,
            'sync_settings': settings,
            'last_run': last_run,
            'credential_warnings': _credential_warnings(connections),
            'selection_required': selected is None and connections.exists(),
        },
    )


@sync_required
@require_http_methods(['GET', 'POST'])
def connection_diagnostics(request):
    connections = ExternalConnection.objects.order_by('slug')
    selected, _selected_slug = _selected_connection(request, connections)
    report = None

    if request.method == 'POST' and selected:
        report = run_connection_diagnostics(selected)
        if report.verdict == 'ok':
            messages.success(request, 'Диагностика завершена без ошибок.')
        elif report.verdict == 'degraded':
            messages.warning(request, 'Диагностика завершена с предупреждениями.')
        else:
            messages.error(request, 'Диагностика обнаружила ошибки.')

    return render(
        request,
        'plans/external_sync_diagnostics.html',
        {
            'connections': connections,
            'selected_connection': selected,
            'report': report,
            'verdict_label': VERDICT_LABELS.get(report.verdict, '') if report else '',
        },
    )


@sync_required
def sync_run_detail(request, run_id):
    sync_run = get_object_or_404(SyncRun.objects.select_related('connection'), pk=run_id)
    return render(
        request,
        'plans/sync_run_detail.html',
        {
            'sync_run': sync_run,
        },
    )


@sync_required
def sync_yandex(request):
    """Устаревший URL — перенаправление на экран синхронизации."""
    return redirect('plans:external_sync_dashboard')
