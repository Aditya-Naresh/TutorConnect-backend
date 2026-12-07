from notifications.models import Notification
from timeslots.models import TimeSlots

from .base import ApiTestCase


class SessionTests(ApiTestCase):
    def create(self, user=None, **overrides):
        data = {"student": self.student.id, "start_time": self.future(), "topic": "Fractions"}
        data.update(overrides)
        return self.post("/sessions/", user or self.tutor, data)

    def test_tutor_schedules_with_assigned_student_and_student_is_notified(self):
        r = self.create()
        self.assertStatus(r, 201)
        self.assertEqual(r.json()["status"], "SCHEDULED")
        self.assertEqual(r.json()["duration_minutes"], 60)
        self.assertTrue(Notification.objects.filter(user=self.student, type="SESSION").exists())

    def test_cannot_schedule_unassigned_student(self):
        r = self.create(student=self.other_student.id)
        self.assertStatus(r, 400)
        self.assertIn("student", r.json()["errors"])

    def test_only_tutors_schedule(self):
        self.assertStatus(self.create(user=self.student), 403)
        self.assertStatus(self.create(user=self.admin), 403)

    def test_no_past_sessions_and_no_overlaps(self):
        self.assertStatus(self.create(start_time=self.future(-2)), 400)
        self.assertStatus(self.create(), 201)
        self.assertStatus(self.create(), 400)

    def test_visibility(self):
        sid = self.create().json()["id"]
        self.assertStatus(self.get(f"/sessions/{sid}/", self.student), 200)
        self.assertStatus(self.get(f"/sessions/{sid}/", self.other_student), 404)
        self.assertStatus(self.get(f"/sessions/{sid}/", self.other_tutor), 404)
        self.assertStatus(self.get(f"/sessions/{sid}/", self.coordinator), 200)
        self.assertEqual(self.get("/sessions/", self.sales).json(), [])

    def test_lifecycle_start_complete(self):
        sid = self.create().json()["id"]
        self.assertStatus(self.post(f"/sessions/{sid}/start/", self.student), 403)
        self.assertEqual(self.post(f"/sessions/{sid}/start/", self.tutor).json()["status"], "ONGOING")
        r = self.post(f"/sessions/{sid}/complete/", self.tutor, {"summary": "Covered halves"})
        self.assertEqual(r.json()["status"], "COMPLETED")
        self.assertEqual(r.json()["summary"], "Covered halves")
        # closed sessions only accept summary edits
        self.assertStatus(self.patch(f"/sessions/{sid}/", self.tutor, {"topic": "x"}), 400)
        self.assertStatus(self.patch(f"/sessions/{sid}/", self.tutor, {"summary": "y"}), 200)

    def test_student_can_cancel_and_tutor_is_notified(self):
        sid = self.create().json()["id"]
        r = self.post(f"/sessions/{sid}/cancel/", self.student, {"reason": "Sick"})
        self.assertEqual(r.json()["status"], "CANCELLED")
        self.assertTrue(Notification.objects.filter(user=self.tutor, type="CANCELLATION").exists())
        self.assertStatus(self.post(f"/sessions/{sid}/cancel/", self.student), 400)

    def test_reschedule_keeps_duration(self):
        sid = self.create(end_time=None).json()["id"]
        r = self.patch(f"/sessions/{sid}/", self.tutor, {"start_time": self.future(48)})
        self.assertStatus(r, 200)
        self.assertEqual(r.json()["duration_minutes"], 60)

    def test_filters(self):
        self.create()
        self.assertEqual(len(self.get("/sessions/", self.tutor, upcoming="true").json()), 1)
        self.assertEqual(len(self.get("/sessions/", self.tutor, status="COMPLETED").json()), 0)

    def test_delete_only_scheduled(self):
        sid = self.create().json()["id"]
        self.assertStatus(self.delete(f"/sessions/{sid}/", self.tutor), 204)
        self.assertFalse(TimeSlots.objects.filter(pk=sid).exists())
