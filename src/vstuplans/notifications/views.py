from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import UserNotification


@login_required
def notification_list(request):
    notes = UserNotification.objects.filter(recipient=request.user)
    return render(request, 'notifications/list.html', {'notifications': notes})


@login_required
@require_POST
def notification_read(request, notification_id):
    note = get_object_or_404(UserNotification, pk=notification_id, recipient=request.user)
    if note.read_at is None:
        note.read_at = timezone.now()
        note.save(update_fields=['read_at'])
    return redirect(note.link or 'notifications:list')
