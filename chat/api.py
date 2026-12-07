import uuid
from datetime import datetime

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.core.exceptions import ValidationError
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404
from ninja import File, Form, Router, Schema, UploadedFile
from ninja.errors import HttpError

from accounts.models import User
from tutorconnect.schemas import UserMini, file_url

from .models import ChatRooms, Messages
from .rules import OPEN_ROLES, can_chat, default_contacts

router = Router(tags=["chat"])

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
ALLOWED_ATTACHMENT_TYPES = ("image/", "application/pdf")


class ContactOut(Schema):
    user: UserMini
    room_id: int | None
    unseen_count: int
    last_message_at: datetime | None


class MessageOut(Schema):
    id: int
    user: int
    username: str
    content: str
    attachment: str | None
    timestamp: datetime
    seen: bool


def message_payload(message, request=None) -> dict:
    context = {"request": request} if request else None
    return {
        "id": message.id,
        "user": message.user_id,
        "username": message.user.get_full_name(),
        "content": message.content or "",
        "attachment": file_url(message.attachment, context),
        "timestamp": message.timestamp.isoformat(),
        "seen": message.seen,
    }


def room_for(a_id, b_id, create=False):
    low, high = sorted([a_id, b_id])
    if create:
        return ChatRooms.objects.get_or_create(user1_id=low, user2_id=high)[0]
    return ChatRooms.objects.filter(user1_id=low, user2_id=high).first()


@router.get("/contacts/", response=list[ContactOut])
def contacts(request, search: str | None = None):
    me = request.auth
    rooms = (
        ChatRooms.objects.filter(Q(user1=me) | Q(user2=me))
        .select_related("user1", "user2")
        .annotate(
            unseen=Count("message", filter=Q(message__seen=False) & ~Q(message__user=me)),
            last_at=Max("message__timestamp"),
        )
    )
    by_partner = {}
    for room in rooms:
        partner = room.user2 if room.user1_id == me.id else room.user1
        by_partner[partner.id] = {"user": partner, "room_id": room.id, "unseen_count": room.unseen, "last_message_at": room.last_at}

    if search:
        s = search.strip()
        pool = User.objects.filter(is_blocked=False).exclude(pk=me.pk).filter(
            Q(first_name__icontains=s) | Q(last_name__icontains=s) | Q(email__icontains=s)
        )
        if me.role not in OPEN_ROLES:
            pool = pool.filter(pk__in=default_contacts(me).values("pk"))
        candidates = [u for u in pool[:30] if can_chat(me, u)]
        result = [by_partner.get(u.id) or {"user": u, "room_id": None, "unseen_count": 0, "last_message_at": None} for u in candidates]
    else:
        for user in default_contacts(me):
            by_partner.setdefault(user.id, {"user": user, "room_id": None, "unseen_count": 0, "last_message_at": None})
        result = list(by_partner.values())

    result.sort(key=lambda c: (c["last_message_at"] is None, -(c["last_message_at"].timestamp() if c["last_message_at"] else 0), c["user"].get_full_name()))
    return result


@router.get("/{user_id}/messages/", response=list[MessageOut])
def history(request, user_id: int):
    partner = get_object_or_404(User, pk=user_id)
    if not can_chat(request.auth, partner):
        raise HttpError(403, "You cannot chat with this user.")
    room = room_for(request.auth.id, partner.id)
    if not room:
        return []
    Messages.objects.filter(chat_room=room, seen=False).exclude(user=request.auth).update(seen=True)
    return [message_payload(m, request) for m in room.message.select_related("user").order_by("timestamp")[:500]]


@router.post("/{user_id}/attachments/", response={201: MessageOut})
def send_attachment(request, user_id: int, attachment: File[UploadedFile], content: Form[str] = ""):
    partner = get_object_or_404(User, pk=user_id)
    if not can_chat(request.auth, partner):
        raise HttpError(403, "You cannot chat with this user.")
    if attachment.size > MAX_ATTACHMENT_BYTES:
        raise ValidationError({"attachment": "Attachments must be under 10 MB."})
    if not (attachment.content_type or "").startswith(ALLOWED_ATTACHMENT_TYPES):
        raise ValidationError({"attachment": "Only images and PDFs can be shared."})
    room = room_for(request.auth.id, partner.id, create=True)
    message = Messages(chat_room=room, user=request.auth, content=content)
    message.attachment.save(f"{uuid.uuid4().hex}_{attachment.name}", attachment, save=False)
    message.save()
    payload = message_payload(message, request)
    try:
        layer = get_channel_layer()
        async_to_sync(layer.group_send)(f"chat_{room.user1_id}_{room.user2_id}", {"type": "chat_message", "message": payload})
        async_to_sync(layer.group_send)(f"chatNotification_{partner.id}", {"type": "update_unseen_count"})
    except Exception:
        pass  # realtime push is best effort; the message is saved
    return 201, payload
