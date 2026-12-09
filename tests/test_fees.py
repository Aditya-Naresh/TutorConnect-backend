from datetime import timedelta

from django.utils import timezone

from accounts.models import StudentProfile
from fees.models import FeeRecord
from notifications.models import Notification

from .base import ApiTestCase


class FeeTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()

    def create(self, user=None, days=10, **overrides):
        data = {"student": self.student.id, "title": "Dec tuition", "amount": "2500", "due_date": (self.today + timedelta(days=days)).isoformat()}
        data.update(overrides)
        return self.post("/fees/", user or self.coordinator, data)

    def test_only_coordinator_and_admin_manage_fees(self):
        self.assertStatus(self.create(user=self.sales), 403)
        self.assertStatus(self.create(user=self.tutor), 403)
        self.assertStatus(self.create(user=self.admin), 201)
        self.assertStatus(self.get("/fees/", self.tutor), 403)

    def test_flip_due_date_keeps_history_and_notifies(self):
        fee = self.create().json()
        new_date = (self.today + timedelta(days=20)).isoformat()
        r = self.post(f"/fees/{fee['id']}/flip-due-date/", self.coordinator, {"new_date": new_date, "reason": "Parent requested"})
        self.assertStatus(r, 200)
        body = r.json()
        self.assertEqual(body["due_date"], new_date)
        self.assertEqual(body["original_due_date"], fee["due_date"])
        self.assertEqual(body["flip_count"], 1)
        self.assertEqual(body["due_date_changes"][0]["reason"], "Parent requested")
        self.assertEqual(body["due_date_changes"][0]["changed_by"]["id"], self.coordinator.id)
        self.assertTrue(Notification.objects.filter(user=self.student, type="FEE", message__contains="moved").exists())

    def test_flip_requires_reason_and_pending_status(self):
        fee = self.create().json()
        new_date = (self.today + timedelta(days=20)).isoformat()
        self.assertStatus(self.post(f"/fees/{fee['id']}/flip-due-date/", self.coordinator, {"new_date": new_date, "reason": ""}), 400)
        self.post(f"/fees/{fee['id']}/mark-paid/", self.coordinator, {"payment_mode": "UPI"})
        r = self.post(f"/fees/{fee['id']}/flip-due-date/", self.coordinator, {"new_date": new_date, "reason": "late"})
        self.assertStatus(r, 400)

    def test_mark_paid_defaults(self):
        fee = self.create().json()
        r = self.post(f"/fees/{fee['id']}/mark-paid/", self.coordinator, {"payment_mode": "UPI", "reference": "TXN1"})
        body = r.json()
        self.assertEqual(body["status"], "PAID")
        self.assertEqual(body["paid_amount"], "2500.00")
        self.assertEqual(body["paid_on"], self.today.isoformat())
        self.assertStatus(self.post(f"/fees/{fee['id']}/mark-paid/", self.coordinator, {}), 400)

    def test_overdue_filter_and_summary(self):
        self.create(days=-3, title="Nov tuition")
        self.create(days=3, title="Dec tuition")
        overdue = self.get("/fees/", self.coordinator, status="OVERDUE").json()["items"]
        self.assertEqual([f["title"] for f in overdue], ["Nov tuition"])
        self.assertEqual(overdue[0]["days_overdue"], 3)
        summary = self.get("/fees/summary/", self.coordinator).json()
        self.assertEqual(summary["overdue_count"], 1)
        self.assertEqual(summary["due_this_week_count"], 1)
        self.assertEqual(float(summary["total_outstanding"]), 5000.0)

    def test_student_sees_only_own_fees(self):
        self.create()
        self.post("/fees/", self.coordinator, {"student": self.other_student.id, "title": "x", "amount": "1", "due_date": self.today.isoformat()})
        mine = self.get("/fees/", self.student).json()["items"]
        self.assertEqual({f["student"]["id"] for f in mine}, {self.student.id})
        self.assertStatus(self.get("/fees/summary/", self.student), 403)

    def test_generate_monthly_fees_skips_duplicates(self):
        StudentProfile.objects.filter(user=self.student).update(monthly_fee=3000)
        payload = {"title": "Jan tuition", "due_date": (self.today + timedelta(days=30)).isoformat()}
        self.assertEqual(self.post("/fees/generate/", self.coordinator, payload).json(), {"created": 1, "skipped": 0})
        self.assertEqual(self.post("/fees/generate/", self.coordinator, payload).json(), {"created": 0, "skipped": 1})
        self.assertEqual(FeeRecord.objects.get(title="Jan tuition").amount, 3000)

    def test_waive_and_reopen(self):
        fee = self.create().json()
        self.assertEqual(self.patch(f"/fees/{fee['id']}/", self.coordinator, {"status": "WAIVED"}).json()["status"], "WAIVED")
        self.assertStatus(self.patch(f"/fees/{fee['id']}/", self.coordinator, {"status": "PAID"}), 400)
