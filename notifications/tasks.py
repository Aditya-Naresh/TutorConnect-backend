import logging

from asgiref.sync import async_to_sync
from celery import shared_task
from channels.layers import get_channel_layer

from .models import Notification
from .schemas import serialize

logger = logging.getLogger(__name__)


@shared_task
def send_notification_task(notification_id, user_id):
    notification = Notification.objects.filter(id=notification_id).first()
    if not notification:
        return
    try:
        channel_layer = get_channel_layer()
        async_to_sync(channel_layer.group_send)(
            f"notifications_{user_id}",
            {
                "type": "notification_message",
                "message": serialize(notification),
                "unread_count": Notification.objects.filter(user_id=user_id, is_read=False).count(),
            },
        )
    except Exception as exc:  # channel layer down: the notification is still stored
        logger.warning("Could not push notification %s: %s", notification_id, exc)
