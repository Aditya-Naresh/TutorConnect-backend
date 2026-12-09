from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile

from academics.performance import categorise, overall_score
from accounts.models import StudentProfile

from .base import ApiTestCase


def pdf(name="paper.pdf"):
    return SimpleUploadedFile(name, b"%PDF-1.4 test", content_type="application/pdf")


QUESTIONS = [
    {"text": "1/2 + 1/2?", "options": ["1", "2"], "correct_option": 0, "marks": 2},
    {"text": "1/4 of 8?", "options": ["2", "4", "6"], "correct_option": 0, "marks": 1},
    {"text": "3/3?", "options": ["0", "1"], "correct_option": 1, "marks": 1},
]


class TestFlowTests(ApiTestCase):
    def make_test(self, **overrides):
        data = {"student": self.student.id, "title": "Fractions quiz", "subject": "Maths", "topic": "Fractions", "questions": QUESTIONS}
        data.update(overrides)
        return self.post("/tests/", self.tutor, data)

    def test_after_session_test_inherits_session_details(self):
        session = self.post(
            "/sessions/", self.tutor, {"student": self.student.id, "start_time": self.future(), "topic": "Decimals"}
        ).json()
        r = self.make_test(student=None, session=session["id"], topic="")
        self.assertStatus(r, 201)
        self.assertEqual(r.json()["topic"], "Decimals")
        self.assertEqual(r.json()["student"]["id"], self.student.id)
        self.assertEqual(self.get(f"/sessions/{session['id']}/", self.tutor).json()["test_count"], 1)

    def test_answers_hidden_until_submitted_then_scored(self):
        test = self.make_test().json()
        self.assertEqual(test["max_score"], 4)

        view = self.get(f"/tests/{test['id']}/", self.student).json()
        self.assertTrue(all(q["correct_option"] is None for q in view["questions"]))

        q = view["questions"]
        answers = {str(q[0]["id"]): 0, str(q[1]["id"]): 2, str(q[2]["id"]): 1}  # 2 + 0 + 1 = 3/4
        r = self.post(f"/tests/{test['id']}/submit/", self.student, {"answers": answers})
        self.assertStatus(r, 200)
        result = r.json()
        self.assertEqual(result["attempt"]["percentage"], 75.0)
        self.assertEqual(result["questions"][1]["correct_option"], 0)

        profile = StudentProfile.objects.get(user=self.student)
        self.assertEqual(float(profile.performance_score), 75.0)
        self.assertEqual(profile.category, "GOOD")

        # single attempt only
        self.assertStatus(self.post(f"/tests/{test['id']}/submit/", self.student, {"answers": answers}), 400)
        # questions frozen after submission
        self.assertStatus(self.patch(f"/tests/{test['id']}/", self.tutor, {"questions": QUESTIONS}), 400)

    def test_cannot_test_unassigned_student(self):
        self.assertStatus(self.make_test(student=self.other_student.id), 400)

    def test_invalid_question_rejected(self):
        bad = [{"text": "?", "options": ["a", "b"], "correct_option": 5}]
        r = self.make_test(questions=bad)
        self.assertStatus(r, 400)

    def test_unpublished_hidden_from_student(self):
        test = self.make_test(is_published=False).json()
        self.assertStatus(self.get(f"/tests/{test['id']}/", self.student), 404)
        self.patch(f"/tests/{test['id']}/", self.tutor, {"is_published": True})
        self.assertStatus(self.get(f"/tests/{test['id']}/", self.student), 200)

    def test_other_student_cannot_see(self):
        test = self.make_test().json()
        self.assertStatus(self.get(f"/tests/{test['id']}/", self.other_student), 404)


class NoteTests(ApiTestCase):
    def test_tutor_shares_with_all_students_and_student_sees_it(self):
        r = self.post(
            "/notes/",
            self.tutor,
            {"title": "Fractions cheat sheet", "body": "Halves...", "all_students": "true", "file": pdf("notes.pdf")},
            multipart=True,
        )
        self.assertStatus(r, 201)
        self.assertEqual([s["id"] for s in r.json()["students"]], [self.student.id])
        self.assertEqual(len(self.get("/notes/", self.student).json()), 1)
        self.assertEqual(self.get("/notes/", self.other_student).json(), [])
        self.assertEqual(self.get("/dashboard/", self.student).json()["recent_notes"][0]["title"], "Fractions cheat sheet")

    def test_tutor_cannot_share_with_unassigned_student(self):
        r = self.post(
            "/notes/", self.tutor, {"title": "x", "body": "y", "student_ids": [self.other_student.id]}, multipart=True
        )
        self.assertStatus(r, 400)

    def test_empty_note_rejected(self):
        r = self.post("/notes/", self.tutor, {"title": "x", "student_ids": [self.student.id]}, multipart=True)
        self.assertStatus(r, 400)

    def test_edit_by_author_only(self):
        note = self.post(
            "/notes/", self.tutor, {"title": "x", "body": "y", "student_ids": [self.student.id]}, multipart=True
        ).json()
        self.assertStatus(self.patch(f"/notes/{note['id']}/", self.student, {"title": "z"}, multipart=True), 403)
        r = self.patch(f"/notes/{note['id']}/", self.tutor, {"title": "z", "is_pinned": "true"}, multipart=True)
        self.assertStatus(r, 200)
        self.assertTrue(r.json()["is_pinned"])


class ExamPaperTests(ApiTestCase):
    def upload(self, user=None, **overrides):
        data = {
            "subject": "Maths",
            "exam_name": "Mid-term",
            "exam_date": date.today().isoformat(),
            "marks_obtained": "45",
            "max_marks": "100",
            "file": pdf(),
        }
        data.update(overrides)
        return self.post("/exam-papers/", user or self.student, data, multipart=True)

    def test_student_uploads_tutor_reviews_and_category_updates(self):
        r = self.upload()
        self.assertStatus(r, 201)
        paper = r.json()
        self.assertEqual(paper["status"], "SUBMITTED")
        self.assertEqual(StudentProfile.objects.get(user=self.student).category, "NEEDS_ATTENTION")

        self.assertStatus(self.post(f"/exam-papers/{paper['id']}/review/", self.other_tutor, {}), 404)
        r = self.post(
            f"/exam-papers/{paper['id']}/review/", self.tutor, {"marks_obtained": "90", "remarks": "Recounted"}
        )
        self.assertStatus(r, 200)
        self.assertEqual(r.json()["status"], "REVIEWED")
        self.assertEqual(r.json()["percentage"], 90.0)
        self.assertEqual(StudentProfile.objects.get(user=self.student).category, "EXCELLENT")

    def test_marks_cannot_exceed_max(self):
        self.assertStatus(self.upload(marks_obtained="120"), 400)

    def test_coordinator_uploads_on_behalf(self):
        self.assertStatus(self.upload(user=self.coordinator), 400)  # student missing
        self.assertStatus(self.upload(user=self.coordinator, student=str(self.student.id)), 201)

    def test_reviewed_paper_only_deleted_by_admin(self):
        paper = self.upload().json()
        self.post(f"/exam-papers/{paper['id']}/review/", self.tutor, {})
        self.assertStatus(self.delete(f"/exam-papers/{paper['id']}/", self.student), 403)
        self.assertStatus(self.delete(f"/exam-papers/{paper['id']}/", self.admin), 204)


class PerformanceTests(ApiTestCase):
    def test_categorisation_thresholds(self):
        self.assertEqual(categorise(None), "NOT_ASSESSED")
        self.assertEqual(categorise(85), "EXCELLENT")
        self.assertEqual(categorise(70), "GOOD")
        self.assertEqual(categorise(50), "AVERAGE")
        self.assertEqual(categorise(49.9), "NEEDS_ATTENTION")
        self.assertEqual(overall_score(50, 100), 80.0)  # 60% exams, 40% tests
        self.assertEqual(overall_score(None, 70), 70)

    def test_report_access(self):
        self.assertStatus(self.get(f"/performance/{self.student.id}/", self.tutor), 200)
        self.assertStatus(self.get(f"/performance/{self.student.id}/", self.other_tutor), 403)
        self.assertStatus(self.get(f"/performance/{self.student.id}/", self.other_student), 403)
        self.assertStatus(self.get(f"/performance/{self.student.id}/", self.sales), 403)
        self.assertStatus(self.get("/performance/me/", self.student), 200)

    def test_overview_filter_by_category(self):
        ExamPaperTests.upload(self, marks_obtained="95")
        rows = self.get("/performance/students/", self.coordinator, category="EXCELLENT").json()
        self.assertEqual([r["id"] for r in rows], [self.student.id])
        tutor_rows = self.get("/performance/students/", self.tutor).json()
        self.assertEqual([r["id"] for r in tutor_rows], [self.student.id])
