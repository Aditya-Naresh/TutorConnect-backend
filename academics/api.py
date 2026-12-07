from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import File, Form, Router, UploadedFile
from ninja.errors import HttpError

from accounts.models import StudentProfile, User, is_assigned
from accounts.permissions import Role, get_student_or_404, require_role, require_student_access
from notifications.models import Notification
from notifications.utils import notify
from timeslots.models import TimeSlots

from .models import ExamPaper, Note, Question, Test, TestAttempt
from .performance import performance_report, recompute_student_performance
from .schemas import (
    ExamPaperIn,
    ExamPaperOut,
    ExamReviewIn,
    NoteIn,
    NoteOut,
    NotePatch,
    StudentPerformanceRow,
    SubmitIn,
    TestDetailOut,
    TestIn,
    TestOut,
    TestPatch,
)

STAFF_VIEWERS = (Role.ADMIN, Role.COORDINATOR)

tests_router = Router(tags=["tests"])
notes_router = Router(tags=["notes"])
exams_router = Router(tags=["exam papers"])
performance_router = Router(tags=["performance"])


# ================================================================ tests


def _tests_visible(user):
    qs = Test.objects.select_related("tutor", "student").prefetch_related(
        "questions", Prefetch("attempts", queryset=TestAttempt.objects.order_by("-started_at"))
    )
    if user.role in STAFF_VIEWERS:
        return qs
    if user.role == Role.TUTOR:
        return qs.filter(tutor=user)
    if user.role == Role.STUDENT:
        return qs.filter(student=user, is_published=True)
    raise HttpError(403, "You do not have access to tests.")


def _replace_questions(test, questions):
    test.questions.all().delete()
    Question.objects.bulk_create(
        Question(
            test=test,
            text=q.text.strip(),
            options=q.options,
            correct_option=q.correct_option,
            marks=q.marks,
            explanation=q.explanation.strip(),
            order=i,
        )
        for i, q in enumerate(questions)
    )


@tests_router.get("/", response=list[TestOut])
def list_tests(request, student: int | None = None, session: int | None = None, state: str | None = None):
    """state: pending (not yet submitted) | completed"""
    qs = _tests_visible(request.auth)
    if student:
        qs = qs.filter(student_id=student)
    if session:
        qs = qs.filter(session_id=session)
    if state == "pending":
        qs = qs.exclude(attempts__submitted_at__isnull=False)
    elif state == "completed":
        qs = qs.filter(attempts__submitted_at__isnull=False)
    return qs.distinct()


@tests_router.post("/", response={201: TestDetailOut})
def create_test(request, payload: TestIn):
    tutor = require_role(request, Role.TUTOR, message="Only tutors can create tests.")
    session = None
    if payload.session:
        session = get_object_or_404(TimeSlots, pk=payload.session, tutor=tutor)
        student = session.student
    elif payload.student:
        student = get_student_or_404(payload.student)
    else:
        raise ValidationError({"student": "Choose a session or a student."})
    if not student or not is_assigned(tutor, student):
        raise ValidationError({"student": "This student is not assigned to you."})

    with transaction.atomic():
        test = Test.objects.create(
            session=session,
            tutor=tutor,
            student=student,
            title=payload.title.strip(),
            subject=payload.subject.strip() or (session.subject.name if session and session.subject else ""),
            topic=payload.topic.strip() or (session.topic if session else ""),
            instructions=payload.instructions,
            duration_minutes=payload.duration_minutes,
            due_at=payload.due_at,
            is_published=payload.is_published,
        )
        _replace_questions(test, payload.questions)
    if test.is_published:
        _announce_test(test)
    return 201, _tests_visible(tutor).get(pk=test.pk)


def _announce_test(test):
    notify(
        test.student,
        Notification.Types.TEST,
        f"New test from {test.tutor.get_full_name()}: {test.title}",
        link=f"/tests/{test.id}",
    )


@tests_router.get("/{test_id}/", response=TestDetailOut)
def get_test(request, test_id: int):
    test = get_object_or_404(_tests_visible(request.auth), pk=test_id)
    return test


@tests_router.patch("/{test_id}/", response=TestDetailOut)
def update_test(request, test_id: int, payload: TestPatch):
    tutor = require_role(request, Role.TUTOR)
    test = get_object_or_404(_tests_visible(tutor), pk=test_id)
    data = payload.dict(exclude_unset=True)
    has_submission = test.attempts.filter(submitted_at__isnull=False).exists()
    if has_submission and ("questions" in data or data.get("is_published") is False):
        raise ValidationError({"detail": "The student already submitted this test; questions can't change."})
    was_published = test.is_published
    with transaction.atomic():
        questions = data.pop("questions", None)
        for key, value in data.items():
            setattr(test, key, value.strip() if isinstance(value, str) else value)
        test.save()
        if questions is not None:
            _replace_questions(test, payload.questions)
    if test.is_published and not was_published:
        _announce_test(test)
    return _tests_visible(tutor).get(pk=test.pk)


@tests_router.delete("/{test_id}/", response={204: None})
def delete_test(request, test_id: int):
    tutor = require_role(request, Role.TUTOR)
    test = get_object_or_404(Test, pk=test_id, tutor=tutor)
    student = test.student
    had_attempt = test.attempts.filter(submitted_at__isnull=False).exists()
    test.delete()
    if had_attempt:
        recompute_student_performance(student)
    return 204, None


@tests_router.post("/{test_id}/start/", response=TestDetailOut)
def start_test(request, test_id: int):
    student = require_role(request, Role.STUDENT)
    test = get_object_or_404(_tests_visible(student), pk=test_id)
    TestAttempt.objects.get_or_create(
        test=test, student=student, defaults={"max_score": sum(q.marks for q in test.questions.all())}
    )
    return _tests_visible(student).get(pk=test.pk)


@tests_router.post("/{test_id}/submit/", response=TestDetailOut)
def submit_test(request, test_id: int, payload: SubmitIn):
    student = require_role(request, Role.STUDENT)
    test = get_object_or_404(_tests_visible(student), pk=test_id)
    questions = list(test.questions.all())
    attempt, _ = TestAttempt.objects.get_or_create(test=test, student=student)
    if attempt.submitted_at:
        raise ValidationError({"detail": "You have already submitted this test."})

    valid_ids = {str(q.id) for q in questions}
    answers = {k: v for k, v in payload.answers.items() if k in valid_ids}
    score = sum(q.marks for q in questions if answers.get(str(q.id)) == q.correct_option)
    attempt.answers = answers
    attempt.score = Decimal(score)
    attempt.max_score = Decimal(sum(q.marks for q in questions))
    attempt.submitted_at = timezone.now()
    attempt.save()  # signal recomputes the student's category

    notify(
        test.tutor,
        Notification.Types.TEST,
        f"{student.get_full_name()} scored {attempt.percentage}% on '{test.title}'",
        link=f"/tests/{test.id}",
    )
    return _tests_visible(student).get(pk=test.pk)


# ================================================================ notes


def _notes_visible(user):
    qs = Note.objects.select_related("author").prefetch_related("students")
    if user.role in STAFF_VIEWERS:
        return qs
    if user.role == Role.TUTOR:
        return qs.filter(author=user)
    if user.role == Role.STUDENT:
        return qs.filter(students=user)
    raise HttpError(403, "You do not have access to notes.")


def _audience(author, student_ids, all_students):
    """Resolve the students a note is shared with, enforcing who may share with whom."""
    if author.role == Role.TUTOR:
        pool = User.objects.filter(
            role=Role.STUDENT, tutor_assignments__tutor=author, tutor_assignments__is_active=True
        ).distinct()
    else:
        pool = User.objects.filter(role=Role.STUDENT, is_blocked=False)
    if all_students:
        return list(pool)
    chosen = list(pool.filter(pk__in=student_ids))
    if len({s.pk for s in chosen}) != len(set(student_ids)):
        raise ValidationError({"student_ids": "You can only share notes with your own students."})
    return chosen


@notes_router.get("/", response=list[NoteOut])
def list_notes(request, student: int | None = None, subject: str | None = None, session: int | None = None):
    qs = _notes_visible(request.auth)
    if student:
        qs = qs.filter(students__id=student)
    if subject:
        qs = qs.filter(subject__iexact=subject)
    if session:
        qs = qs.filter(session_id=session)
    return qs.distinct()


@notes_router.post("/", response={201: NoteOut})
def create_note(request, payload: Form[NoteIn], file: File[UploadedFile] = None):
    author = require_role(request, Role.TUTOR, Role.ADMIN, Role.COORDINATOR)
    if not (payload.body.strip() or payload.link.strip() or file):
        raise ValidationError({"body": "Add some text, a link or a file."})
    students = _audience(author, payload.student_ids, payload.all_students)
    if not students:
        raise ValidationError({"student_ids": "Choose at least one student."})
    session = None
    if payload.session:
        session = get_object_or_404(TimeSlots, pk=payload.session)
        if author.role == Role.TUTOR and session.tutor_id != author.id:
            raise HttpError(403, "That session isn't yours.")
    note = Note(
        author=author,
        title=payload.title.strip(),
        subject=payload.subject.strip(),
        body=payload.body,
        link=payload.link.strip(),
        session=session,
        is_pinned=payload.is_pinned,
        file=file,
    )
    note.full_clean()
    with transaction.atomic():
        note.save()
        note.students.set(students)
    notify(
        students,
        Notification.Types.NOTE,
        f"{author.get_full_name()} shared notes: {note.title}",
        link="/notes",
    )
    return 201, _notes_visible(author).get(pk=note.pk)


@notes_router.patch("/{note_id}/", response=NoteOut)
def update_note(request, note_id: int, payload: Form[NotePatch], file: File[UploadedFile] = None):
    user = request.auth
    note = get_object_or_404(Note, pk=note_id)
    if note.author_id != user.id and user.role != Role.ADMIN:
        raise HttpError(403, "Only the author can edit this note.")
    data = payload.dict(exclude_unset=True)
    student_ids = data.pop("student_ids", None)
    remove_file = data.pop("remove_file", False)
    for key, value in data.items():
        if value is not None:
            setattr(note, key, value.strip() if isinstance(value, str) and key != "body" else value)
    if file is not None:
        if note.file:
            note.file.storage.delete(note.file.name)
        note.file = file
    elif remove_file and note.file:
        note.file.storage.delete(note.file.name)
        note.file = None
    note.full_clean()
    with transaction.atomic():
        note.save()
        if student_ids is not None:
            students = _audience(note.author, student_ids, False)
            if not students:
                raise ValidationError({"student_ids": "Choose at least one student."})
            note.students.set(students)
    return _notes_visible(user).get(pk=note.pk)


@notes_router.delete("/{note_id}/", response={204: None})
def delete_note(request, note_id: int):
    user = request.auth
    note = get_object_or_404(Note, pk=note_id)
    if note.author_id != user.id and user.role != Role.ADMIN:
        raise HttpError(403, "Only the author can delete this note.")
    note.delete()
    return 204, None


# ================================================================ exam papers


def _exams_visible(user):
    qs = ExamPaper.objects.select_related("student", "uploaded_by", "reviewed_by")
    if user.role in STAFF_VIEWERS:
        return qs
    if user.role == Role.TUTOR:
        return qs.filter(student__tutor_assignments__tutor=user, student__tutor_assignments__is_active=True).distinct()
    if user.role == Role.STUDENT:
        return qs.filter(student=user)
    raise HttpError(403, "You do not have access to exam papers.")


@exams_router.get("/", response=list[ExamPaperOut])
def list_exam_papers(request, student: int | None = None, status: str | None = None, subject: str | None = None):
    qs = _exams_visible(request.auth)
    if student:
        qs = qs.filter(student_id=student)
    if status:
        qs = qs.filter(status=status.upper())
    if subject:
        qs = qs.filter(subject__iexact=subject)
    return qs


@exams_router.post("/", response={201: ExamPaperOut})
def upload_exam_paper(request, payload: Form[ExamPaperIn], file: File[UploadedFile]):
    user = request.auth
    if user.role == Role.STUDENT:
        student = user
    else:
        require_role(request, Role.TUTOR, Role.COORDINATOR, Role.ADMIN)
        if not payload.student:
            raise ValidationError({"student": "Choose the student this paper belongs to."})
        student = get_student_or_404(payload.student)
        require_student_access(request, student)
    if payload.marks_obtained > payload.max_marks:
        raise ValidationError({"marks_obtained": "Marks obtained cannot exceed maximum marks."})
    paper = ExamPaper(
        student=student,
        uploaded_by=user,
        subject=payload.subject.strip(),
        exam_name=payload.exam_name.strip(),
        exam_date=payload.exam_date,
        marks_obtained=payload.marks_obtained,
        max_marks=payload.max_marks,
        file=file,
    )
    paper.full_clean()
    paper.save()
    if user.role == Role.STUDENT:
        reviewers = User.objects.filter(
            role=Role.TUTOR, student_assignments__student=student, student_assignments__is_active=True
        ).distinct()
        notify(
            list(reviewers),
            Notification.Types.EXAM,
            f"{student.get_full_name()} uploaded a {paper.subject} exam paper ({paper.exam_name}) for review",
            link="/exam-papers",
        )
    return 201, paper


@exams_router.get("/{paper_id}/", response=ExamPaperOut)
def get_exam_paper(request, paper_id: int):
    return get_object_or_404(_exams_visible(request.auth), pk=paper_id)


@exams_router.post("/{paper_id}/review/", response=ExamPaperOut)
def review_exam_paper(request, paper_id: int, payload: ExamReviewIn):
    reviewer = require_role(request, Role.TUTOR, Role.COORDINATOR, Role.ADMIN)
    paper = get_object_or_404(_exams_visible(reviewer), pk=paper_id)
    if payload.marks_obtained is not None:
        paper.marks_obtained = payload.marks_obtained
    if payload.max_marks is not None:
        paper.max_marks = payload.max_marks
    paper.remarks = payload.remarks.strip()
    paper.status = ExamPaper.Status.REVIEWED
    paper.reviewed_by = reviewer
    paper.reviewed_at = timezone.now()
    paper.full_clean()
    paper.save()  # signal recomputes the student's category
    notify(
        paper.student,
        Notification.Types.EXAM,
        f"{reviewer.get_full_name()} reviewed your {paper.subject} paper ({paper.exam_name}): {paper.percentage}%",
        link="/exam-papers",
    )
    return paper


@exams_router.delete("/{paper_id}/", response={204: None})
def delete_exam_paper(request, paper_id: int):
    user = request.auth
    paper = get_object_or_404(_exams_visible(user), pk=paper_id)
    own_unreviewed = paper.uploaded_by_id == user.id and paper.status == ExamPaper.Status.SUBMITTED
    if not (own_unreviewed or user.role == Role.ADMIN):
        raise HttpError(403, "Reviewed papers can only be removed by an admin.")
    paper.delete()
    return 204, None


# ================================================================ performance


@performance_router.get("/students/", response=list[StudentPerformanceRow])
def students_overview(request, category: str | None = None, search: str | None = None):
    """Students with their cached score/category (staff: all, tutor: their own)."""
    user = require_role(request, Role.ADMIN, Role.COORDINATOR, Role.TUTOR)
    profiles = StudentProfile.objects.select_related("user").filter(user__role=Role.STUDENT)
    if user.role == Role.TUTOR:
        profiles = profiles.filter(
            user__tutor_assignments__tutor=user, user__tutor_assignments__is_active=True
        ).distinct()
    if category:
        profiles = profiles.filter(category=category.upper())
    if search:
        profiles = profiles.filter(
            Q(user__first_name__icontains=search) | Q(user__last_name__icontains=search) | Q(user__email__icontains=search)
        )
    return [
        {
            "id": p.user_id,
            "full_name": p.user.get_full_name(),
            "email": p.user.email,
            "grade": p.grade,
            "performance_score": float(p.performance_score) if p.performance_score is not None else None,
            "category": p.category,
            "performance_updated_at": p.performance_updated_at,
        }
        for p in profiles.order_by("-performance_score", "user__first_name")
    ]


@performance_router.get("/me/", response=dict)
def my_performance(request):
    student = require_role(request, Role.STUDENT)
    return performance_report(student)


@performance_router.get("/{student_id}/", response=dict)
def student_performance(request, student_id: int):
    student = get_student_or_404(student_id)
    require_student_access(request, student)
    return performance_report(student)


@performance_router.post("/recompute/", response=dict)
def recompute_all(request):
    require_role(request, Role.ADMIN)
    count = 0
    for student in User.objects.filter(role=Role.STUDENT):
        recompute_student_performance(student)
        count += 1
    return {"recomputed": count}
