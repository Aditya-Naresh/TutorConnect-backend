from channels.db import database_sync_to_async

from tutorconnect.tasks_util import dispatch

from .models import Notification
from .schemas import serialize


def notify(users, type, message, link=None):
    """Create a notification for each user and push it over the websocket."""
    from .tasks import send_notification_task

    if users is None or not hasattr(users, "__iter__"):
        users = [users]
    created = []
    for user in users:
        if user is None:
            continue
        notification = Notification.objects.create(user=user, type=type, message=message[:500], link=link)
        dispatch(send_notification_task, notification.id, user.id)
        created.append(notification)
    return created


def unread_count(user):
    return Notification.objects.filter(user=user, is_read=False).count()


@database_sync_to_async
def get_unread_notifications(user):
    return [serialize(n) for n in Notification.objects.filter(user=user, is_read=False)[:50]]


@database_sync_to_async
def get_unread_count(user):
    return unread_count(user)
