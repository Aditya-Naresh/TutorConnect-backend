import re

from django.core import mail

from accounts.models import User

from .base import PASSWORD, ApiTestCase


class AuthTests(ApiTestCase):
    def test_login_returns_tokens_and_user(self):
        r = self.post("/accounts/login/", data={"email": "TUTOR@example.com", "password": PASSWORD})
        self.assertStatus(r, 200)
        body = r.json()
        self.assertIn("access", body)
        self.assertEqual(body["user"]["role"], "TUTOR")

    def test_login_wrong_password_is_generic(self):
        r = self.post("/accounts/login/", data={"email": "tutor@example.com", "password": "nope"})
        self.assertStatus(r, 401)
        r2 = self.post("/accounts/login/", data={"email": "ghost@example.com", "password": "nope"})
        self.assertEqual(r.json()["detail"], r2.json()["detail"])

    def test_blocked_user_cannot_login_or_use_token(self):
        self.student.is_blocked = True
        self.student.save()
        self.assertStatus(self.post("/accounts/login/", data={"email": "student@example.com", "password": PASSWORD}), 403)
        self.assertStatus(self.get("/accounts/me/", self.student), 401)

    def test_refresh_rotates_and_revokes(self):
        tokens = self.post("/accounts/login/", data={"email": "tutor@example.com", "password": PASSWORD}).json()
        r = self.post("/accounts/token/refresh/", data={"refresh": tokens["refresh"]})
        self.assertStatus(r, 200)
        # the old refresh token is now revoked
        self.assertStatus(self.post("/accounts/token/refresh/", data={"refresh": tokens["refresh"]}), 401)

    def test_logout_revokes_refresh_token(self):
        tokens = self.post("/accounts/login/", data={"email": "tutor@example.com", "password": PASSWORD}).json()
        self.assertStatus(self.post("/accounts/logout/", self.tutor, {"refresh": tokens["refresh"]}), 204)
        self.assertStatus(self.post("/accounts/token/refresh/", data={"refresh": tokens["refresh"]}), 401)

    def test_access_token_cannot_be_used_as_refresh(self):
        tokens = self.post("/accounts/login/", data={"email": "tutor@example.com", "password": PASSWORD}).json()
        self.assertStatus(self.post("/accounts/token/refresh/", data={"refresh": tokens["access"]}), 401)

    def test_unauthenticated_requests_rejected(self):
        self.assertStatus(self.get("/accounts/me/"), 401)

    def test_no_public_signup_endpoint(self):
        self.assertStatus(self.post("/accounts/signup/", data={}), 404)


class ProfileTests(ApiTestCase):
    def test_user_cannot_change_own_role_via_me(self):
        r = self.patch("/accounts/me/", self.student, {"first_name": "New", "role": "ADMIN"}, multipart=True)
        self.assertStatus(r, 200)
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, "New")
        self.assertEqual(self.student.role, "STUDENT")

    def test_student_me_includes_profile(self):
        body = self.get("/accounts/me/", self.student).json()
        self.assertEqual(body["student_profile"]["category"], "NOT_ASSESSED")

    def test_change_password(self):
        r = self.post(
            "/accounts/me/change-password/", self.tutor, {"current_password": PASSWORD, "new_password": "An0ther!pass"}
        )
        self.assertStatus(r, 200)
        self.tutor.refresh_from_db()
        self.assertTrue(self.tutor.check_password("An0ther!pass"))


class InviteFlowTests(ApiTestCase):
    def test_sales_creates_student_and_student_sets_password(self):
        with self.captureOnCommitCallbacks(execute=True):
            r = self.post(
                "/users/",
                self.sales,
                {
                    "email": "new@example.com",
                    "first_name": "Nia",
                    "role": "STUDENT",
                    "student_profile": {"grade": "Grade 9", "monthly_fee": "2500"},
                    "tutor_ids": [self.tutor.id],
                },
            )
        self.assertStatus(r, 201)
        body = r.json()
        self.assertEqual(body["student_profile"]["grade"], "Grade 9")
        self.assertEqual([t["id"] for t in body["tutors"]], [self.tutor.id])
        self.assertEqual(len(mail.outbox), 1)

        uid, token = re.search(r"/set-password/([^/]+)/([^\s/]+)", mail.outbox[0].body).groups()
        r = self.post(
            "/accounts/set-password/",
            data={"uidb64": uid, "token": token, "password": "Brand!New9", "confirm_password": "Brand!New9"},
        )
        self.assertStatus(r, 200)
        self.assertStatus(self.post("/accounts/login/", data={"email": "new@example.com", "password": "Brand!New9"}), 200)
        # links are single-use
        r = self.post(
            "/accounts/set-password/",
            data={"uidb64": uid, "token": token, "password": "Other!New9", "confirm_password": "Other!New9"},
        )
        self.assertStatus(r, 400)

    def test_forgot_password_does_not_reveal_accounts(self):
        a = self.post("/accounts/forgot-password/", data={"email": "tutor@example.com"})
        b = self.post("/accounts/forgot-password/", data={"email": "ghost@example.com"})
        self.assertEqual(a.json(), b.json())


class UserManagementPermissionTests(ApiTestCase):
    def test_sales_cannot_create_tutors(self):
        r = self.post("/users/", self.sales, {"email": "t@example.com", "first_name": "T", "role": "TUTOR"})
        self.assertStatus(r, 403)

    def test_admin_creates_tutor_with_subjects(self):
        r = self.post(
            "/users/",
            self.admin,
            {"email": "t@example.com", "first_name": "T", "role": "TUTOR", "subjects": ["Maths", "Physics"], "password": "Tut0r!pass"},
        )
        self.assertStatus(r, 201)
        self.assertEqual(sorted(s["name"] for s in r.json()["subjects"]), ["Maths", "Physics"])

    def test_coordinator_cannot_create_users(self):
        r = self.post("/users/", self.coordinator, {"email": "x@example.com", "first_name": "X", "role": "STUDENT"})
        self.assertStatus(r, 403)

    def test_tutor_and_student_cannot_list_users(self):
        self.assertStatus(self.get("/users/", self.tutor), 403)
        self.assertStatus(self.get("/users/", self.student), 403)

    def test_staff_filter_lists_only_staff_roles(self):
        roles = {u["role"] for u in self.get("/users/", self.admin, staff="true").json()["items"]}
        self.assertEqual(roles, {"ADMIN", "SALES", "COORDINATOR"})
        # Sales can't see staff accounts, so the filter yields nothing rather than leaking them.
        self.assertEqual(self.get("/users/", self.sales, staff="true").json()["count"], 0)

    def test_sales_cannot_see_staff(self):
        self.assertStatus(self.get("/users/", self.sales, role="ADMIN"), 403)
        roles = {u["role"] for u in self.get("/users/", self.sales).json()["items"]}
        self.assertTrue(roles <= {"STUDENT", "TUTOR"})

    def test_only_admin_blocks(self):
        self.assertStatus(self.patch(f"/users/{self.student.id}/", self.sales, {"is_blocked": True}), 403)
        self.assertStatus(self.patch(f"/users/{self.student.id}/", self.admin, {"is_blocked": True}), 200)

    def test_coordinator_can_edit_student_fee_profile_only(self):
        r = self.patch(f"/users/{self.student.id}/", self.coordinator, {"student_profile": {"monthly_fee": "3000"}})
        self.assertStatus(r, 200)
        self.assertEqual(r.json()["student_profile"]["monthly_fee"], "3000.00")
        self.assertStatus(self.patch(f"/users/{self.student.id}/", self.coordinator, {"first_name": "X"}), 403)

    def test_duplicate_email_rejected_with_field_error(self):
        r = self.post("/users/", self.admin, {"email": "student@example.com", "first_name": "Dup", "role": "STUDENT"})
        self.assertStatus(r, 400)
        self.assertIn("email", r.json()["errors"])

    def test_validation_errors_are_uniform(self):
        r = self.post("/users/", self.admin, {"first_name": "No email", "role": "STUDENT"})
        self.assertStatus(r, 400)
        self.assertIn("email", r.json()["errors"])

    def test_assignments(self):
        r = self.post("/assignments/", self.sales, {"student": self.other_student.id, "tutor": self.other_tutor.id})
        self.assertStatus(r, 201)
        mine = self.get("/users/my-students/", self.other_tutor).json()
        self.assertEqual([s["id"] for s in mine], [self.other_student.id])
        self.assertStatus(self.delete(f"/assignments/{r.json()['id']}/", self.sales), 204)
        self.assertEqual(self.get("/users/my-students/", self.other_tutor).json(), [])

    def test_tutor_cannot_assign(self):
        r = self.post("/assignments/", self.tutor, {"student": self.other_student.id, "tutor": self.tutor.id})
        self.assertStatus(r, 403)


class DashboardTests(ApiTestCase):
    def test_every_role_gets_a_dashboard(self):
        for user in (self.admin, self.sales, self.coordinator, self.tutor, self.student):
            r = self.get("/dashboard/", user)
            self.assertStatus(r, 200)
            self.assertEqual(r.json()["role"], user.role)


class SanityTests(ApiTestCase):
    def test_health_and_docs(self):
        self.assertStatus(self.get("/health/"), 200)
        self.assertStatus(self.client.get("/api/openapi.json"), 200)

    def test_student_profile_created_automatically(self):
        u = User.objects.create_user(email="auto@example.com", first_name="A", role=User.Role.STUDENT)
        self.assertTrue(hasattr(u, "student_profile"))
