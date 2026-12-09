from django.shortcuts import get_object_or_404
from ninja import Router, Schema

from .models import Notification
from .schemas import NotificationOut

router = Router(tags=["notifications"])


class NotificationList(Schema):
    unread_count: int
    results: list[NotificationOut]


class UnreadCount(Schema):
    unread_count: int


class NotificationPatch(Schema):
    is_read: bool


@router.get("/", response=NotificationList)
def list_notifications(request, unread: bool = False):
    qs = Notification.objects.filter(user=request.auth)
    unread_count = qs.filter(is_read=False).count()
    if unread:
        qs = qs.filter(is_read=False)
    return {"unread_count": unread_count, "results": list(qs[:100])}


@router.post("/mark-all-read/", response=UnreadCount)
def mark_all_read(request):
    Notification.objects.filter(user=request.auth, is_read=False).update(is_read=True)
    return {"unread_count": 0}


@router.patch("/{notification_id}/", response=NotificationOut)
def update_notification(request, notification_id: int, payload: NotificationPatch):
    notification = get_object_or_404(Notification, pk=notification_id, user=request.auth)
    notification.is_read = payload.is_read
    notification.save(update_fields=["is_read"])
    return notification
