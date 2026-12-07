import json
from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import TutorAssignment, User
from tutorconnect.auth import issue_tokens

PASSWORD = "Str0ng!pass"


@override_settings(
    CELERY_TASK_ALWAYS_EAGER=True,
    CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}},
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class ApiTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = cls.make_user("admin@example.com", User.Role.ADMIN, "Ada")
        cls.sales = cls.make_user("sales@example.com", User.Role.SALES, "Sam")
        cls.coordinator = cls.make_user("coord@example.com", User.Role.COORDINATOR, "Cora")
        cls.tutor = cls.make_user("tutor@example.com", User.Role.TUTOR, "Tia")
        cls.other_tutor = cls.make_user("tutor2@example.com", User.Role.TUTOR, "Theo")
        cls.student = cls.make_user("student@example.com", User.Role.STUDENT, "Stu")
        cls.other_student = cls.make_user("student2@example.com", User.Role.STUDENT, "Sia")
        TutorAssignment.objects.create(student=cls.student, tutor=cls.tutor, assigned_by=cls.admin)

    def setUp(self):
        super().setUp()
        cache.clear()  # reset auth throttling between tests

    @staticmethod
    def make_user(email, role, first_name="Test"):
        return User.objects.create_user(
            email=email, first_name=first_name, last_name="User", password=PASSWORD, role=role, is_verified=True
        )

    # ------------------------------------------------------------ request helpers

    def _headers(self, user):
        return {"HTTP_AUTHORIZATION": f"Bearer {issue_tokens(user)['access']}"} if user else {}

    def api(self, method, path, user=None, data=None, multipart=False):
        url = f"/api{path}"
        kwargs = self._headers(user)
        fn = getattr(self.client, method)
        if method == "get":
            return fn(url, data or {}, **kwargs)
        if multipart:
            if method != "post":
                # Django's test client only encodes multipart for POST; build it for PATCH.
                from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart

                return fn(url, encode_multipart(BOUNDARY, data or {}), content_type=MULTIPART_CONTENT, **kwargs)
            return fn(url, data or {}, **kwargs)
        return fn(url, json.dumps(data or {}), content_type="application/json", **kwargs)

    def get(self, path, user=None, **params):
        return self.api("get", path, user, params)

    def post(self, path, user=None, data=None, **kw):
        return self.api("post", path, user, data, **kw)

    def patch(self, path, user=None, data=None, **kw):
        return self.api("patch", path, user, data, **kw)

    def delete(self, path, user=None):
        return self.api("delete", path, user)

    def assertStatus(self, response, code):
        self.assertEqual(response.status_code, code, getattr(response, "content", b"")[:500])

    @staticmethod
    def future(hours=24):
        return (timezone.now() + timedelta(hours=hours)).replace(microsecond=0).isoformat()
