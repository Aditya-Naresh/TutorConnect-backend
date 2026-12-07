"""Live session room: WebRTC signalling + shared whiteboard for one tuition session.

Protocol (JSON messages):
  server → client  {"type": "welcome", "you": id}
  server → client  {"type": "peer-joined" | "peer-left", "user": id, "name": str}
  client → server  {"type": "peer-present", "name": str}         reply to peer-joined so both sides know each other
  client → server  {"type": "offer" | "answer" | "ice", ...}      relayed to the other participant
  client → server  {"type": "draw" | "clear", ...}                 relayed to the other participant
  client → server  {"type": "end"}                                  relayed (tutor ended the call)

Once both sides know each other, the participant with the lower user id creates the WebRTC offer.
The consumer is stateless, so it works across multiple server processes.
"""

import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.db.models import Q

from timeslots.models import TimeSlots

RELAYED_TYPES = {"peer-present", "offer", "answer", "ice", "draw", "clear", "end", "media-state"}
MAX_MESSAGE_BYTES = 256 * 1024


class SessionRoomConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.user = self.scope.get("user")
        if not self.user or not self.user.is_authenticated:
            await self.close(code=4401)
            return
        try:
            self.session_id = int(self.scope["url_route"]["kwargs"]["session_id"])
        except (KeyError, ValueError):
            await self.close(code=4400)
            return
        if not await self._is_participant():
            await self.close(code=4403)
            return

        self.group_name = f"session_room_{self.session_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

        await self.send(text_data=json.dumps({"type": "welcome", "you": self.user.id}))
        await self._broadcast({"type": "peer-joined", "user": self.user.id, "name": self.user.get_full_name()})

    async def disconnect(self, close_code):
        if not hasattr(self, "group_name"):
            return
        await self._broadcast({"type": "peer-left", "user": self.user.id, "name": self.user.get_full_name()})
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    @database_sync_to_async
    def _is_participant(self):
        return TimeSlots.objects.filter(
            Q(tutor=self.user) | Q(student=self.user),
            pk=self.session_id,
            status__in=TimeSlots.ACTIVE_STATUSES,
        ).exists()

    async def receive(self, text_data=None, bytes_data=None):
        if not text_data or len(text_data) > MAX_MESSAGE_BYTES:
            return
        try:
            data = json.loads(text_data)
        except json.JSONDecodeError:
            return
        if data.get("type") not in RELAYED_TYPES:
            return
        data["from"] = self.user.id
        data["name"] = self.user.get_full_name()
        await self._broadcast(data)

    async def _broadcast(self, payload):
        await self.channel_layer.group_send(
            self.group_name,
            {"type": "room_message", "payload": payload, "sender_channel": self.channel_name},
        )

    async def room_message(self, event):
        # Never echo a message back to the socket that sent it.
        if event.get("sender_channel") == self.channel_name:
            return
        await self.send(text_data=json.dumps(event["payload"]))
