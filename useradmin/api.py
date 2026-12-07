"""User management (Admin / Sales / Coordinator), tutor assignments and role dashboards."""

from datetime import datetime

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Prefetch, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import Field, Query, Router, Schema
from ninja.errors import HttpError
from ninja.pagination import PageNumberPagination, paginate
from pydantic import EmailStr

from accounts.models import StudentProfile, Subject, TutorAssignment, User
from accounts.permissions import Role, require_role
from accounts.schemas import StudentProfileIn, StudentProfileOut, StudentProfilePatch
from accounts.tasks import send_invite_email_task
from tutorconnect.schemas import Message, UserMini, file_url
from tutorconnect.tasks_util import dispatch

router = Router(tags=["users"])

# Who may list/view which roles.
VIEWABLE_ROLES = {
    Role.ADMIN: set(Role.values),
    Role.SALES: {Role.STUDENT, Role.TUTOR},
    Role.COORDINATOR: {Role.STUDENT, Role.TUTOR},
}
# Who may create which roles.
CREATABLE_ROLES = {
    Role.ADMIN: set(Role.values),
    Role.SALES: {Role.STUDENT},
}


# ---------------------------------------------------------------- schemas


class SubjectMini(Schema):
    id: int
    name: str


class UserOut(Schema):
    id: int
    email: str
    first_name: str
    last_name: str
    full_name: str
    role: str
    phone_number: str | None
    profile_pic: str | None
    is_blocked: bool
    is_verified: bool
    date_joined: datetime
    last_login: datetime | None
    student_profile: StudentProfileOut | None = None
    tutors: list[UserMini] = []
    subjects: list[SubjectMini] = []
    student_count: int = 0

    @staticmethod
    def resolve_full_name(obj):
        return obj.get_full_name()

    @staticmethod
    def resolve_phone_number(obj):
        return str(obj.phone_number) if obj.phone_number else None

    @staticmethod
    def resolve_profile_pic(obj, context):
        return file_url(obj.profile_pic, context)

    @staticmethod
    def resolve_student_profile(obj):
        return getattr(obj, "student_profile", None) if obj.role == Role.STUDENT else None

    @staticmethod
    def resolve_tutors(obj):
        if obj.role != Role.STUDENT:
            return []
        return [a.tutor for a in obj.tutor_assignments.all() if a.is_active]

    @staticmethod
    def resolve_subjects(obj):
        return list(obj.subjects.all()) if obj.role == Role.TUTOR else []

    @staticmethod
    def resolve_student_count(obj):
        if obj.role != Role.TUTOR:
            return 0
        return len({a.student_id for a in obj.student_assignments.all() if a.is_active})


class UserDetailOut(UserOut):
    created_by: UserMini | None


class UserCreateIn(Schema):
    email: EmailStr
    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str = Field("", max_length=100)
    phone_number: str | None = None
    role: Role
    password: str | None = Field(None, description="Leave empty to email an invite link instead")
    student_profile: StudentProfileIn | None = None
    tutor_ids: list[int] = []
    subjects: list[str] = Field([], description="For tutors: subjects they teach")


class UserPatch(Schema):
    first_name: str | None = Field(None, min_length=1, max_length=100)
    last_name: str | None = Field(None, max_length=100)
    phone_number: str | None = None
    is_blocked: bool | None = None
    student_profile: StudentProfilePatch | None = None


class UserFilters(Schema):
    role: Role | None = None
    search: str | None = None
    category: StudentProfile.Category | None = None
    blocked: bool | None = None
    grade: str | None = None
    unassigned: bool = Field(False, description="Students without an active tutor")
    staff: bool = Field(False, description="Only admin, sales and coordinator accounts")


class AssignmentOut(Schema):
    id: int
    student: UserMini
    tutor: UserMini
    subject: SubjectMini | None
    is_active: bool
    created_at: datetime
    assigned_by: UserMini | None


class AssignmentIn(Schema):
    student: int
    tutor: int
    subject: int | None = None


class MyStudentOut(Schema):
    id: int
    full_name: str
    email: str
    profile_pic: str | None
    grade: str
    category: str
    performance_score: float | None
    subjects: list[str]

    @staticmethod
    def resolve_full_name(obj):
        return obj.get_full_name()

    @staticmethod
    def resolve_profile_pic(obj, context):
        return file_url(obj.profile_pic, context)

    @staticmethod
    def resolve_grade(obj):
        return obj.student_profile.grade

    @staticmethod
    def resolve_category(obj):
        return obj.student_profile.category

    @staticmethod
    def resolve_performance_score(obj):
        score = obj.student_profile.performance_score
        return float(score) if score is not None else None

    @staticmethod
    def resolve_subjects(obj, context):
        tutor = context["request"].auth
        return sorted(
            {a.subject.name for a in obj.tutor_assignments.all() if a.tutor_id == tutor.id and a.is_active and a.subject}
        )


# ---------------------------------------------------------------- helpers


def _user_qs():
    return (
        User.objects.select_related("student_profile", "created_by")
        .prefetch_related(
            Prefetch("tutor_assignments", queryset=TutorAssignment.objects.select_related("tutor")),
            "student_assignments",
            "subjects",
        )
        .order_by("first_name", "last_name")
    )


def _require_manager(request):
    return require_role(request, Role.ADMIN, Role.SALES, Role.COORDINATOR)


def _get_viewable_user(request, user_id):
    viewer = _require_manager(request)
    user = get_object_or_404(_user_qs(), pk=user_id)
    if user.role not in VIEWABLE_ROLES[viewer.role]:
        raise HttpError(403, "You cannot view this user.")
    return user


def _assign(student, tutor, subject, by):
    if student.role != Role.STUDENT:
        raise ValidationError({"student": "Pick a student."})
    if tutor.role != Role.TUTOR:
        raise ValidationError({"tutor": "Pick a tutor."})
    if subject and subject.owner_id != tutor.id:
        raise ValidationError({"subject": "That subject belongs to a different tutor."})
    assignment, created = TutorAssignment.objects.get_or_create(
        student=student, tutor=tutor, subject=subject, defaults={"assigned_by": by}
    )
    if not created and not assignment.is_active:
        assignment.is_active = True
        assignment.assigned_by = by
        assignment.save(update_fields=["is_active", "assigned_by"])
    return assignment


# ---------------------------------------------------------------- users


@router.get("/", response=list[UserOut])
@paginate(PageNumberPagination)
def list_users(request, filters: Query[UserFilters]):
    viewer = _require_manager(request)
    allowed = VIEWABLE_ROLES[viewer.role]
    qs = _user_qs().filter(role__in=allowed)
    if filters.role:
        if filters.role not in allowed:
            raise HttpError(403, "You cannot list these users.")
        qs = qs.filter(role=filters.role)
    if filters.search:
        s = filters.search.strip()
        qs = qs.filter(
            Q(first_name__icontains=s) | Q(last_name__icontains=s) | Q(email__icontains=s) | Q(phone_number__icontains=s)
        )
    if filters.category:
        qs = qs.filter(student_profile__category=filters.category)
    if filters.blocked is not None:
        qs = qs.filter(is_blocked=filters.blocked)
    if filters.grade:
        qs = qs.filter(student_profile__grade__iexact=filters.grade)
    if filters.unassigned:
        qs = qs.filter(role=Role.STUDENT).exclude(tutor_assignments__is_active=True)
    if filters.staff:
        qs = qs.filter(role__in=[Role.ADMIN, Role.SALES, Role.COORDINATOR])
    return qs


@router.post("/", response={201: UserDetailOut})
def create_user(request, payload: UserCreateIn):
    creator = _require_manager(request)
    if payload.role not in CREATABLE_ROLES.get(creator.role, set()):
        raise HttpError(403, f"You cannot create {payload.role.label.lower()} accounts.")
    if User.objects.filter(email__iexact=payload.email).exists():
        raise ValidationError({"email": "A user with this email already exists."})
    if payload.password:
        from django.contrib.auth import password_validation

        try:
            password_validation.validate_password(payload.password)
        except ValidationError as exc:
            raise ValidationError({"password": exc.messages})

    with transaction.atomic():
        user = User(
            email=payload.email.lower(),
            first_name=payload.first_name.strip(),
            last_name=payload.last_name.strip(),
            phone_number=(payload.phone_number or "").strip() or None,
            role=payload.role,
            created_by=creator,
            is_staff=payload.role == Role.ADMIN,
        )
        if payload.password:
            user.set_password(payload.password)
            user.is_verified = True
        else:
            user.set_unusable_password()
        user.full_clean(exclude=["password"])
        user.save()

        if user.role == Role.STUDENT:
            profile = user.student_profile
            if payload.student_profile:
                for key, value in payload.student_profile.dict().items():
                    setattr(profile, key, value or ("" if key != "monthly_fee" else 0))
                profile.save()
            for tutor in User.objects.filter(pk__in=payload.tutor_ids, role=Role.TUTOR):
                _assign(user, tutor, None, creator)
        if user.role == Role.TUTOR:
            for name in {s.strip() for s in payload.subjects if s.strip()}:
                Subject.objects.create(owner=user, name=name)

    if not payload.password:
        dispatch(send_invite_email_task, user.pk)
    return 201, _user_qs().get(pk=user.pk)


@router.get("/my-students/", response=list[MyStudentOut])
def my_students(request):
    """A tutor's active students."""
    tutor = require_role(request, Role.TUTOR)
    return (
        User.objects.filter(role=Role.STUDENT, tutor_assignments__tutor=tutor, tutor_assignments__is_active=True)
        .select_related("student_profile")
        .prefetch_related(Prefetch("tutor_assignments", queryset=TutorAssignment.objects.select_related("subject")))
        .distinct()
        .order_by("first_name")
    )


@router.get("/{user_id}/", response=UserDetailOut)
def get_user(request, user_id: int):
    return _get_viewable_user(request, user_id)


@router.patch("/{user_id}/", response=UserDetailOut)
def update_user(request, user_id: int, payload: UserPatch):
    editor = _require_manager(request)
    user = _get_viewable_user(request, user_id)
    data = payload.dict(exclude_unset=True)
    profile_data = data.pop("student_profile", None)

    if editor.role == Role.COORDINATOR:
        # Coordinators look after fees: they may only edit the student's profile.
        if data or user.role != Role.STUDENT:
            raise HttpError(403, "Coordinators can only edit student profiles.")
    elif editor.role == Role.SALES and user.role != Role.STUDENT:
        raise HttpError(403, "Sales can only edit students.")
    if "is_blocked" in data:
        if editor.role != Role.ADMIN:
            raise HttpError(403, "Only admins can block or unblock accounts.")
        if user.pk == editor.pk:
            raise ValidationError({"is_blocked": "You cannot block your own account."})

    for key in ("first_name", "last_name"):
        if data.get(key) is not None:
            setattr(user, key, data[key].strip())
    if "phone_number" in data:
        user.phone_number = (data["phone_number"] or "").strip() or None
    if "is_blocked" in data:
        user.is_blocked = data["is_blocked"]
    with transaction.atomic():
        user.full_clean(exclude=["password"])
        user.save()
        if profile_data and user.role == Role.STUDENT:
            profile = user.student_profile
            for key, value in profile_data.items():
                if value is not None:
                    setattr(profile, key, value)
            profile.save()
    return _user_qs().get(pk=user.pk)


@router.delete("/{user_id}/", response={204: None})
def delete_user(request, user_id: int):
    admin = require_role(request, Role.ADMIN)
    user = get_object_or_404(User, pk=user_id)
    if user.pk == admin.pk:
        raise ValidationError({"detail": "You cannot delete your own account."})
    user.delete()
    return 204, None


@router.post("/{user_id}/resend-invite/", response=Message)
def resend_invite(request, user_id: int):
    creator = _require_manager(request)
    user = _get_viewable_user(request, user_id)
    if user.role not in CREATABLE_ROLES.get(creator.role, set()):
        raise HttpError(403, "You cannot invite this user.")
    dispatch(send_invite_email_task, user.pk)
    return {"message": f"Invite sent to {user.email}."}


# ---------------------------------------------------------------- assignments

assignments_router = Router(tags=["assignments"])


@assignments_router.get("/", response=list[AssignmentOut])
def list_assignments(request, student: int | None = None, tutor: int | None = None, active: bool = True):
    user = request.auth
    qs = TutorAssignment.objects.select_related("student", "tutor", "subject", "assigned_by")
    if user.role == Role.TUTOR:
        qs = qs.filter(tutor=user)
    elif user.role == Role.STUDENT:
        qs = qs.filter(student=user)
    elif user.role not in (Role.ADMIN, Role.SALES, Role.COORDINATOR):
        raise HttpError(403, "Forbidden")
    if student:
        qs = qs.filter(student_id=student)
    if tutor:
        qs = qs.filter(tutor_id=tutor)
    if active:
        qs = qs.filter(is_active=True)
    return qs


@assignments_router.post("/", response={201: AssignmentOut})
def create_assignment(request, payload: AssignmentIn):
    by = require_role(request, Role.ADMIN, Role.SALES)
    student = get_object_or_404(User, pk=payload.student)
    tutor = get_object_or_404(User, pk=payload.tutor)
    subject = get_object_or_404(Subject, pk=payload.subject) if payload.subject else None
    try:
        assignment = _assign(student, tutor, subject, by)
    except IntegrityError:
        raise ValidationError({"detail": "This assignment already exists."})
    return 201, assignment


@assignments_router.delete("/{assignment_id}/", response={204: None})
def end_assignment(request, assignment_id: int):
    require_role(request, Role.ADMIN, Role.SALES)
    assignment = get_object_or_404(TutorAssignment, pk=assignment_id)
    assignment.is_active = False
    assignment.save(update_fields=["is_active"])
    return 204, None


# ---------------------------------------------------------------- dashboards

dashboard_router = Router(tags=["dashboard"])


def _category_distribution(students_qs):
    rows = (
        StudentProfile.objects.filter(user__in=students_qs)
        .values("category")
        .annotate(count=Count("id"))
    )
    counts = {c: 0 for c in StudentProfile.Category.values}
    for row in rows:
        counts[row["category"]] = row["count"]
    return counts


def _session_row(s):
    return {
        "id": s.id,
        "start_time": s.start_time.isoformat(),
        "end_time": s.end_time.isoformat(),
        "status": s.status,
        "topic": s.topic,
        "subject_name": s.subject.name if s.subject else "",
        "tutor_name": s.tutor.get_full_name(),
        "student_name": s.student.get_full_name() if s.student else "",
    }


@dashboard_router.get("/", response=dict)
def dashboard(request):
    from academics.models import ExamPaper, Note, Test, TestAttempt
    from fees.api import fee_summary
    from fees.models import FeeRecord
    from timeslots.models import TimeSlots

    user = request.auth
    now = timezone.now()
    today = timezone.localdate()
    month_start = today.replace(day=1)
    students = User.objects.filter(role=Role.STUDENT)
    upcoming = TimeSlots.objects.filter(
        end_time__gte=now, status__in=TimeSlots.ACTIVE_STATUSES
    ).select_related("tutor", "student", "subject")

    if user.role == Role.ADMIN:
        by_role = dict(User.objects.values_list("role").annotate(c=Count("id")))
        return {
            "role": user.role,
            "users_by_role": {r: by_role.get(r, 0) for r in Role.values},
            "blocked_users": User.objects.filter(is_blocked=True).count(),
            "sessions": {
                "upcoming": upcoming.count(),
                "ongoing": TimeSlots.objects.filter(status=TimeSlots.Status.ONGOING).count(),
                "completed_this_month": TimeSlots.objects.filter(
                    status=TimeSlots.Status.COMPLETED, start_time__date__gte=month_start
                ).count(),
                "cancelled_this_month": TimeSlots.objects.filter(
                    status=TimeSlots.Status.CANCELLED, start_time__date__gte=month_start
                ).count(),
            },
            "fees": fee_summary(),
            "categories": _category_distribution(students),
            "unassigned_students": students.exclude(tutor_assignments__is_active=True).count(),
            "new_students_this_month": students.filter(date_joined__date__gte=month_start).count(),
        }

    if user.role == Role.SALES:
        mine = students.filter(created_by=user)
        recent = mine.select_related("student_profile").order_by("-date_joined")[:8]
        return {
            "role": user.role,
            "students_created": mine.count(),
            "students_created_this_month": mine.filter(date_joined__date__gte=month_start).count(),
            "total_students": students.count(),
            "unassigned_students": students.exclude(tutor_assignments__is_active=True).count(),
            "recent_students": [
                {
                    "id": s.id,
                    "full_name": s.get_full_name(),
                    "email": s.email,
                    "grade": s.student_profile.grade,
                    "date_joined": s.date_joined.isoformat(),
                    "has_tutor": s.tutor_assignments.filter(is_active=True).exists(),
                }
                for s in recent
            ],
            "tutors": User.objects.filter(role=Role.TUTOR, is_blocked=False).count(),
        }

    if user.role == Role.COORDINATOR:
        overdue = (
            FeeRecord.objects.filter(status=FeeRecord.Status.PENDING, due_date__lt=today)
            .select_related("student")
            .order_by("due_date")[:8]
        )
        return {
            "role": user.role,
            "fees": fee_summary(),
            "overdue_fees": [
                {
                    "id": f.id,
                    "student_id": f.student_id,
                    "student_name": f.student.get_full_name(),
                    "title": f.title,
                    "amount": str(f.amount),
                    "due_date": f.due_date.isoformat(),
                    "days_overdue": f.days_overdue,
                }
                for f in overdue
            ],
            "categories": _category_distribution(students),
            "exam_papers_pending_review": ExamPaper.objects.filter(status=ExamPaper.Status.SUBMITTED).count(),
            "total_students": students.count(),
            "sessions_today": TimeSlots.objects.filter(start_time__date=today).exclude(
                status=TimeSlots.Status.CANCELLED
            ).count(),
        }

    if user.role == Role.TUTOR:
        my_students = students.filter(tutor_assignments__tutor=user, tutor_assignments__is_active=True).distinct()
        mine = upcoming.filter(tutor=user)
        return {
            "role": user.role,
            "student_count": my_students.count(),
            "upcoming_sessions": [_session_row(s) for s in mine[:6]],
            "sessions_today": mine.filter(start_time__date=today).count(),
            "completed_without_test": TimeSlots.objects.filter(
                tutor=user, status=TimeSlots.Status.COMPLETED, tests__isnull=True
            ).count(),
            "exam_papers_pending_review": ExamPaper.objects.filter(
                student__in=my_students, status=ExamPaper.Status.SUBMITTED
            ).count(),
            "recent_attempts": [
                {
                    "id": a.id,
                    "test_id": a.test_id,
                    "test_title": a.test.title,
                    "student_name": a.student.get_full_name(),
                    "percentage": a.percentage,
                    "submitted_at": a.submitted_at.isoformat(),
                }
                for a in TestAttempt.objects.filter(test__tutor=user, submitted_at__isnull=False)
                .select_related("test", "student")
                .order_by("-submitted_at")[:6]
            ],
            "categories": _category_distribution(my_students),
        }

    # Student
    profile = user.student_profile
    pending_tests = Test.objects.filter(student=user, is_published=True).exclude(
        attempts__student=user, attempts__submitted_at__isnull=False
    )
    next_fee = (
        FeeRecord.objects.filter(student=user, status=FeeRecord.Status.PENDING).order_by("due_date").first()
    )
    return {
        "role": user.role,
        "upcoming_sessions": [_session_row(s) for s in upcoming.filter(student=user)[:6]],
        "pending_tests": [
            {
                "id": t.id,
                "title": t.title,
                "subject": t.subject,
                "topic": t.topic,
                "due_at": t.due_at.isoformat() if t.due_at else None,
                "tutor_name": t.tutor.get_full_name(),
            }
            for t in pending_tests.select_related("tutor")[:6]
        ],
        "recent_notes": [
            {
                "id": n.id,
                "title": n.title,
                "subject": n.subject,
                "author_name": n.author.get_full_name(),
                "created_at": n.created_at.isoformat(),
                "is_pinned": n.is_pinned,
            }
            for n in Note.objects.filter(students=user).select_related("author")[:6]
        ],
        "performance": {
            "score": float(profile.performance_score) if profile.performance_score is not None else None,
            "category": profile.category,
        },
        "next_fee": (
            {
                "id": next_fee.id,
                "title": next_fee.title,
                "amount": str(next_fee.amount),
                "due_date": next_fee.due_date.isoformat(),
                "is_overdue": next_fee.is_overdue,
            }
            if next_fee
            else None
        ),
        "exam_papers": ExamPaper.objects.filter(student=user).count(),
        "sessions_completed": TimeSlots.objects.filter(student=user, status=TimeSlots.Status.COMPLETED).count(),
    }
