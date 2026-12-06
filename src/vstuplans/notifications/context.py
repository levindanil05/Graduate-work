from .models import UserNotification


def notification_context(request) -> dict:
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return {'unread_notifications': 0}
    return {
        'unread_notifications': UserNotification.objects.filter(
            recipient=user,
            read_at__isnull=True,
        ).count(),
    }
