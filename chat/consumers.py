import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.db.models import Q

from accounts.models import User

from .api import message_payload, room_for
from .models import Messages
from .rules import can_chat

MAX_MESSAGE_LENGTH = 4000


class ChatConsumer(AsyncWebsocketConsumer):
    """One-to-one chat with the user in the URL. Text only; attachments go through the REST endpoint."""

    async def connect(self):
        self.user = self.scope.get("user")
        if not self.user or not self.user.is_authenticated:
            await self.close(code=4401)
            return
        try:
            self.partner_id = int(self.scope["url_route"]["kwargs"]["id"])
        except (KeyError, ValueError):
            await self.close(code=4400)
            return
        if not await self._allowed():
            await self.close(code=4403)
            return
        self.room = await database_sync_to_async(room_for)(self.user.id, self.partner_id, True)
        self.group_name = f"chat_{self.room.user1_id}_{self.room.user2_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        await self._mark_seen()

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    @database_sync_to_async
    def _allowed(self):
        partner = User.objects.filter(pk=self.partner_id).first()
        return can_chat(self.user, partner)

    @database_sync_to_async
    def _mark_seen(self):
        Messages.objects.filter(chat_room=self.room, seen=False).exclude(user=self.user).update(seen=True)

    @database_sync_to_async
    def _save(self, content):
        message = Messages.objects.create(chat_room=self.room, user=self.user, content=content)
        return message_payload(message)

    async def receive(self, text_data=None, bytes_data=None):
        try:
            data = json.loads(text_data or "{}")
        except json.JSONDecodeError:
            return
        if data.get("type") == "seen":
            await self._mark_seen()
            await self.channel_layer.group_send(f"chatNotification_{self.user.id}", {"type": "update_unseen_count"})
            return
        content = (data.get("message") or "").strip()[:MAX_MESSAGE_LENGTH]
        if not content:
            return
        payload = await self._save(content)
        await self.channel_layer.group_send(self.group_name, {"type": "chat_message", "message": payload})
        await self.channel_layer.group_send(f"chatNotification_{self.partner_id}", {"type": "update_unseen_count"})

    async def chat_message(self, event):
        await self.send(text_data=json.dumps({"type": "message", "message": event["message"]}))


class ChatNotificationConsumer(AsyncWebsocketConsumer):
    """Pushes the user's total unread chat count whenever it may have changed."""

    async def connect(self):
        self.user = self.scope.get("user")
        if not self.user or not self.user.is_authenticated:
            await self.close(code=4401)
            return
        self.group_name = f"chatNotification_{self.user.id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        await self.update_unseen_count({})

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    @database_sync_to_async
    def _counts(self):
        unseen = (
            Messages.objects.filter(seen=False)
            .filter(Q(chat_room__user1=self.user) | Q(chat_room__user2=self.user))
            .exclude(user=self.user)
        )
        return {
            "unread_messages": unseen.count(),
            "unread_conversations": unseen.values("chat_room").distinct().count(),
        }

    async def update_unseen_count(self, event):
        await self.send(text_data=json.dumps({"type": "unread", **(await self._counts())}))

