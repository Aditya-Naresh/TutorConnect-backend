from django.urls import re_path

from .consumers import SessionRoomConsumer

websocket_urlpatterns = [
    re_path(r"^ws/session/(?P<session_id>\d+)/$", SessionRoomConsumer.as_asgi()),
]
