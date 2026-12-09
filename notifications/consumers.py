import json

from channels.generic.websocket import AsyncWebsocketConsumer

from .utils import get_unread_count


class NotificationConsumer(AsyncWebsocketConsumer):
    """Server → client push of new notifications. Clients never send on this socket."""

    async def connect(self):
        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return
        self.group_name = f"notifications_{user.id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        await self.send(text_data=json.dumps({"type": "unread_count", "unread_count": await get_unread_count(user)}))

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None):
        pass

    async def notification_message(self, event):
        await self.send(
            text_data=json.dumps(
                {
                    "type": "notification",
                    "notification": event["message"],
                    "unread_count": event.get("unread_count"),
                }
            )
        )
