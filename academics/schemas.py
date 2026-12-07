from datetime import date, datetime
from decimal import Decimal

from ninja import Field, Schema
from pydantic import field_validator, model_validator

from tutorconnect.schemas import UserMini, file_url


# ---------------------------------------------------------------- tests


class QuestionIn(Schema):
    text: str = Field(..., min_length=1)
    options: list[str] = Field(..., min_length=2, max_length=8)
    correct_option: int = Field(..., ge=0)
    marks: int = Field(1, ge=1, le=100)
    explanation: str = ""

    @field_validator("options")
    @classmethod
    def strip_options(cls, value):
        cleaned = [o.strip() for o in value]
        if any(not o for o in cleaned):
            raise ValueError("Options cannot be empty.")
        return cleaned

    @model_validator(mode="after")
    def check_correct(self):
        if self.correct_option >= len(self.options):
            raise ValueError("correct_option must point to one of the options.")
        return self


class QuestionOut(Schema):
    id: int
    text: str
    options: list[str]
    marks: int
    order: int
    # Hidden (null) for students until they submit.
    correct_option: int | None = None
    explanation: str | None = None


class AttemptSummary(Schema):
    id: int
    score: Decimal
    max_score: Decimal
    percentage: float | None
    started_at: datetime
    submitted_at: datetime | None


class TestBase(Schema):
    title: str = Field(..., min_length=1, max_length=200)
    subject: str = Field("", max_length=100)
    topic: str = Field("", max_length=200)
    instructions: str = ""
    duration_minutes: int | None = Field(None, ge=1, le=600)
    due_at: datetime | None = None
    is_published: bool = True


class TestIn(TestBase):
    session: int | None = None
    student: int | None = None
    questions: list[QuestionIn] = Field(..., min_length=1, max_length=100)


class TestPatch(Schema):
    title: str | None = Field(None, min_length=1, max_length=200)
    subject: str | None = Field(None, max_length=100)
    topic: str | None = Field(None, max_length=200)
    instructions: str | None = None
    duration_minutes: int | None = Field(None, ge=1, le=600)
    due_at: datetime | None = None
    is_published: bool | None = None
    questions: list[QuestionIn] | None = Field(None, min_length=1, max_length=100)


class TestOut(Schema):
    id: int
    title: str
    subject: str
    topic: str
    session: int | None = Field(None, alias="session_id")
    tutor: UserMini
    student: UserMini
    question_count: int
    max_score: int
    duration_minutes: int | None
    due_at: datetime | None
    is_published: bool
    created_at: datetime
    attempt: AttemptSummary | None = None

    @staticmethod
    def resolve_question_count(obj):
        return len(obj.questions.all())

    @staticmethod
    def resolve_max_score(obj):
        return sum(q.marks for q in obj.questions.all())

    @staticmethod
    def resolve_attempt(obj):
        attempts = list(obj.attempts.all())
        return attempts[0] if attempts else None


def _latest_attempt(test):
    return next(iter(test.attempts.all()), None)


def _reveal_answers(test, context) -> bool:
    """Students only see correct answers after they submit; staff and tutors always do."""
    if context["request"].auth.role != "STUDENT":
        return True
    attempt = _latest_attempt(test)
    return bool(attempt and attempt.submitted_at)


class TestDetailOut(TestOut):
    instructions: str
    questions: list[QuestionOut]
    answers: dict[str, int] | None = None

    @staticmethod
    def resolve_questions(obj, context):
        reveal = _reveal_answers(obj, context)
        return [
            {
                "id": q.id,
                "text": q.text,
                "options": q.options,
                "marks": q.marks,
                "order": q.order,
                "correct_option": q.correct_option if reveal else None,
                "explanation": q.explanation if reveal else None,
            }
            for q in obj.questions.all()
        ]

    @staticmethod
    def resolve_answers(obj):
        attempt = _latest_attempt(obj)
        return attempt.answers if attempt else None


class SubmitIn(Schema):
    answers: dict[str, int] = Field(..., description="{question_id: chosen option index}")


# ---------------------------------------------------------------- notes


class NoteOut(Schema):
    id: int
    title: str
    subject: str
    body: str
    link: str
    file: str | None
    file_name: str | None
    is_pinned: bool
    session: int | None = Field(None, alias="session_id")
    author: UserMini
    students: list[UserMini]
    created_at: datetime
    updated_at: datetime

    @staticmethod
    def resolve_file(obj, context):
        return file_url(obj.file, context)

    @staticmethod
    def resolve_file_name(obj):
        return obj.file.name.rsplit("/", 1)[-1] if obj.file else None

    @staticmethod
    def resolve_students(obj, context):
        # Students only see themselves in the audience list.
        viewer = context["request"].auth
        students = list(obj.students.all())
        return [s for s in students if s.id == viewer.id] if viewer.role == "STUDENT" else students


class NoteIn(Schema):
    title: str = Field(..., min_length=1, max_length=200)
    subject: str = Field("", max_length=100)
    body: str = ""
    link: str = ""
    session: int | None = None
    student_ids: list[int] = []
    all_students: bool = False
    is_pinned: bool = False


class NotePatch(Schema):
    title: str | None = Field(None, min_length=1, max_length=200)
    subject: str | None = Field(None, max_length=100)
    body: str | None = None
    link: str | None = None
    is_pinned: bool | None = None
    student_ids: list[int] | None = None
    remove_file: bool = False


# ---------------------------------------------------------------- exam papers


class ExamPaperOut(Schema):
    id: int
    student: UserMini
    uploaded_by: UserMini | None
    subject: str
    exam_name: str
    exam_date: date
    file: str | None
    marks_obtained: Decimal
    max_marks: Decimal
    percentage: float | None
    status: str
    reviewed_by: UserMini | None
    reviewed_at: datetime | None
    remarks: str
    created_at: datetime

    @staticmethod
    def resolve_file(obj, context):
        return file_url(obj.file, context)


class ExamPaperIn(Schema):
    student: int | None = Field(None, description="Required when staff upload on a student's behalf")
    subject: str = Field(..., min_length=1, max_length=100)
    exam_name: str = Field(..., min_length=1, max_length=200)
    exam_date: date
    marks_obtained: Decimal = Field(..., ge=0)
    max_marks: Decimal = Field(..., gt=0)


class ExamReviewIn(Schema):
    marks_obtained: Decimal | None = Field(None, ge=0)
    max_marks: Decimal | None = Field(None, gt=0)
    remarks: str = ""


# ---------------------------------------------------------------- performance


class StudentPerformanceRow(Schema):
    id: int
    full_name: str
    email: str
    grade: str
    performance_score: float | None
    category: str
    performance_updated_at: datetime | None
