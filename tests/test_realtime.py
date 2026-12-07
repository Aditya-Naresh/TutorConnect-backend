from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.test import TransactionTestCase, override_settings

from accounts.models import TutorAssignment, User
from chat.rules import can_chat
from timeslots.models import TimeSlots
from tutorconnect.asgi import application
from tutorconnect.auth import issue_tokens

from .base import PASSWORD, ApiTestCase


class ChatRuleTests(ApiTestCase):
    def test_rules(self):
        self.assertTrue(can_chat(self.tutor, self.student))
        self.assertFalse(can_chat(self.other_tutor, self.student))
        self.assertFalse(can_chat(self.student, self.other_student))
        self.assertTrue(can_chat(self.coordinator, self.other_student))
        self.assertTrue(can_chat(self.sales, self.student))
        self.assertFalse(can_chat(self.sales, self.tutor))

    def test_contacts_and_history_permissions(self):
        ids = {c["user"]["id"] for c in self.get("/chat/contacts/", self.student).json()}
        self.assertIn(self.tutor.id, ids)
        self.assertNotIn(self.other_tutor.id, ids)
        self.assertStatus(self.get(f"/chat/{self.other_student.id}/messages/", self.student), 403)
        self.assertStatus(self.get(f"/chat/{self.tutor.id}/messages/", self.student), 200)


@override_settings(CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}, ALLOWED_HOSTS=["*"])
class WebsocketTests(TransactionTestCase):
    def setUp(self):
        self.tutor = User.objects.create_user("t@example.com", "T", password=PASSWORD, role="TUTOR")
        self.student = User.objects.create_user("s@example.com", "S", password=PASSWORD, role="STUDENT")
        self.stranger = User.objects.create_user("x@example.com", "X", password=PASSWORD, role="STUDENT")
        TutorAssignment.objects.create(student=self.student, tutor=self.tutor)

    def connect(self, path, user=None):
        token = issue_tokens(user)["access"] if user else "bad"
        return WebsocketCommunicator(application, f"{path}?token={token}", headers=[(b"origin", b"http://localhost")])

    def test_anonymous_rejected(self):
        async def run():
            comm = self.connect("/ws/notifications/")
            connected, _ = await comm.connect()
            self.assertFalse(connected)

        async_to_sync(run)()

    def test_chat_between_assigned_pair_and_stranger_rejected(self):
        async def run():
            a = self.connect(f"/ws/chat/{self.student.id}/", self.tutor)
            b = self.connect(f"/ws/chat/{self.tutor.id}/", self.student)
            self.assertTrue((await a.connect())[0])
            self.assertTrue((await b.connect())[0])
            await a.send_json_to({"message": "Hello!"})
            msg = await b.receive_json_from(timeout=2)
            self.assertEqual(msg["message"]["content"], "Hello!")
            await a.disconnect()
            await b.disconnect()

            s = self.connect(f"/ws/chat/{self.tutor.id}/", self.stranger)
            self.assertFalse((await s.connect())[0])

        async_to_sync(run)()

    def test_session_room_signalling(self):
        from django.utils import timezone

        session = TimeSlots.objects.create(
            tutor=self.tutor, student=self.student, start_time=timezone.now() + timezone.timedelta(hours=1)
        )

        async def run():
            t = self.connect(f"/ws/session/{session.id}/", self.tutor)
            self.assertTrue((await t.connect())[0])
            self.assertEqual((await t.receive_json_from())["type"], "welcome")

            s = self.connect(f"/ws/session/{session.id}/", self.student)
            self.assertTrue((await s.connect())[0])
            self.assertEqual((await s.receive_json_from())["type"], "welcome")
            joined = await t.receive_json_from(timeout=2)
            self.assertEqual(joined["type"], "peer-joined")

            await t.send_json_to({"type": "offer", "sdp": "x"})
            offer = await s.receive_json_from(timeout=2)
            self.assertEqual((offer["type"], offer["from"]), ("offer", self.tutor.id))
            self.assertTrue(await t.receive_nothing())  # no echo to sender

            x = self.connect(f"/ws/session/{session.id}/", self.stranger)
            self.assertFalse((await x.connect())[0])
            await t.disconnect()
            await s.disconnect()

        async_to_sync(run)()
