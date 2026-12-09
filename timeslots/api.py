from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import Field, Query, Router, Schema
from ninja.errors import HttpError

from accounts.models import Subject, User
from accounts.permissions import Role, require_role
from notifications.models import Notification
from notifications.utils import notify

from .models import TimeSlots

router = Router(tags=["sessions"])


# ---------------------------------------------------------------- schemas


class SessionOut(Schema):
    id: int
    start_time: datetime
    end_time: datetime
    duration_minutes: int
    status: str
    tutor: int = Field(..., alias="tutor_id")
    tutor_name: str
    student: int | None = Field(None, alias="student_id")
    student_name: str
    subject: int | None = Field(None, alias="subject_id")
    subject_name: str
    topic: str
    summary: str
    cancelled_by: int | None = Field(None, alias="cancelled_by_id")
    cancel_reason: str
    test_count: int
    note_count: int
    created: datetime

    @staticmethod
    def resolve_tutor_name(obj):
        return obj.tutor.get_full_name()

    @staticmethod
    def resolve_student_name(obj):
        return obj.student.get_full_name() if obj.student else ""

    @staticmethod
    def resolve_subject_name(obj):
        return obj.subject.name if obj.subject else ""

    @staticmethod
    def resolve_test_count(obj):
        return obj.tests.count()

    @staticmethod
    def resolve_note_count(obj):
        return obj.notes.count()


class SessionIn(Schema):
    student: int
    start_time: datetime
    end_time: datetime | None = None
    subject: int | None = None
    topic: str = Field("", max_length=200)


class SessionPatch(Schema):
    start_time: datetime | None = None
    end_time: datetime | None = None
    subject: int | None = None
    topic: str | None = Field(None, max_length=200)
    summary: str | None = None


class CancelIn(Schema):
    reason: str = Field("", max_length=300)


class CompleteIn(Schema):
    summary: str | None = None


class SessionFilters(Schema):
    status: str | None = Field(None, description="Comma-separated statuses")
    student: int | None = None
    tutor: int | None = None
    start: datetime | None = Field(None, alias="from")
    end: datetime | None = Field(None, alias="to")
    upcoming: bool = False
    past: bool = False


# ---------------------------------------------------------------- helpers


def sessions_visible_to(user):
    qs = TimeSlots.objects.select_related("tutor", "student", "subject")
    if user.role in (Role.ADMIN, Role.COORDINATOR):
        return qs
    if user.role == Role.TUTOR:
        return qs.filter(tutor=user)
    if user.role == Role.STUDENT:
        return qs.filter(student=user)
    return qs.none()


def _when(session):
    return timezone.localtime(session.start_time).strftime("%a %d %b, %I:%M %p")


def _get(request, session_id):
    return get_object_or_404(sessions_visible_to(request.auth), pk=session_id)


def _require_tutor_owner(request, session):
    if not (request.auth.role == Role.TUTOR and session.tutor_id == request.auth.id):
        raise HttpError(403, "Only the session's tutor can do this.")


def _aware(dt):
    return timezone.make_aware(dt) if dt and timezone.is_naive(dt) else dt


# ---------------------------------------------------------------- endpoints


@router.get("/", response=list[SessionOut])
def list_sessions(request, filters: Query[SessionFilters]):
    qs = sessions_visible_to(request.auth)
    if filters.status:
        qs = qs.filter(status__in=[s.strip().upper() for s in filters.status.split(",")])
    if filters.student:
        qs = qs.filter(student_id=filters.student)
    if filters.tutor:
        qs = qs.filter(tutor_id=filters.tutor)
    if filters.start:
        qs = qs.filter(end_time__gte=_aware(filters.start))
    if filters.end:
        qs = qs.filter(start_time__lte=_aware(filters.end))
    if filters.upcoming:
        qs = qs.filter(end_time__gte=timezone.now(), status__in=TimeSlots.ACTIVE_STATUSES)
    if filters.past:
        qs = qs.filter(start_time__lt=timezone.now()).order_by("-start_time")
    return qs[:500]


@router.post("/", response={201: SessionOut})
def create_session(request, payload: SessionIn):
    tutor = require_role(request, Role.TUTOR, message="Only tutors can schedule sessions.")
    start = _aware(payload.start_time)
    if start < timezone.now():
        raise ValidationError({"start_time": "Sessions cannot be scheduled in the past."})
    session = TimeSlots(
        tutor=tutor,
        student=get_object_or_404(User, pk=payload.student),
        start_time=start,
        end_time=_aware(payload.end_time) or start + timedelta(hours=1),
        subject=get_object_or_404(Subject, pk=payload.subject) if payload.subject else None,
        topic=payload.topic.strip(),
    )
    session.clean()
    session.save()
    notify(
        session.student,
        Notification.Types.SESSION,
        f"{tutor.get_full_name()} scheduled a session on {_when(session)}"
        + (f" ({session.topic})" if session.topic else ""),
        link=f"/sessions/{session.id}",
    )
    return 201, session


@router.get("/{session_id}/", response=SessionOut)
def get_session(request, session_id: int):
    return _get(request, session_id)


@router.patch("/{session_id}/", response=SessionOut)
def update_session(request, session_id: int, payload: SessionPatch):
    session = _get(request, session_id)
    _require_tutor_owner(request, session)
    data = payload.dict(exclude_unset=True)
    closed = session.status not in TimeSlots.ACTIVE_STATUSES
    if closed and set(data) - {"summary"}:
        raise ValidationError({"detail": "Completed or cancelled sessions can only have their summary edited."})

    old_start = session.start_time
    duration = session.end_time - session.start_time
    if "start_time" in data and data["start_time"]:
        session.start_time = _aware(data["start_time"])
        session.end_time = session.start_time + duration
    if data.get("end_time"):
        session.end_time = _aware(data["end_time"])
    if "subject" in data:
        session.subject = get_object_or_404(Subject, pk=data["subject"]) if data["subject"] else None
    for field in ("topic", "summary"):
        if data.get(field) is not None:
            setattr(session, field, data[field])
    if session.start_time != old_start and session.start_time < timezone.now():
        raise ValidationError({"start_time": "Sessions cannot be moved into the past."})
    session.clean()
    session.save()
    if session.start_time != old_start:
        notify(
            session.student,
            Notification.Types.UPDATE,
            f"Your session with {session.tutor.get_full_name()} moved to {_when(session)}",
            link=f"/sessions/{session.id}",
        )
    return session


@router.delete("/{session_id}/", response={204: None})
def delete_session(request, session_id: int):
    session = _get(request, session_id)
    _require_tutor_owner(request, session)
    if session.status != TimeSlots.Status.SCHEDULED:
        raise ValidationError({"detail": "Only scheduled sessions can be deleted. Cancel it instead."})
    session.delete()
    return 204, None


@router.post("/{session_id}/cancel/", response=SessionOut)
def cancel_session(request, session_id: int, payload: CancelIn):
    session = _get(request, session_id)
    user = request.auth
    if user.role not in (Role.ADMIN, Role.COORDINATOR) and user.id not in (session.tutor_id, session.student_id):
        raise HttpError(403, "You cannot cancel this session.")
    if session.status not in TimeSlots.ACTIVE_STATUSES:
        raise ValidationError({"detail": "This session is already closed."})
    session.status = TimeSlots.Status.CANCELLED
    session.cancelled_by = user
    session.cancel_reason = payload.reason.strip()
    session.save(update_fields=["status", "cancelled_by", "cancel_reason", "modified"])
    others = [u for u in (session.tutor, session.student) if u and u.id != user.id]
    notify(
        others,
        Notification.Types.CANCELLATION,
        f"{user.get_full_name()} cancelled the session on {_when(session)}"
        + (f": {session.cancel_reason}" if session.cancel_reason else ""),
        link=f"/sessions/{session.id}",
    )
    return session


@router.post("/{session_id}/start/", response=SessionOut)
def start_session(request, session_id: int):
    session = _get(request, session_id)
    _require_tutor_owner(request, session)
    if session.status == TimeSlots.Status.ONGOING:
        return session
    if session.status != TimeSlots.Status.SCHEDULED:
        raise ValidationError({"detail": "Only scheduled sessions can be started."})
    session.status = TimeSlots.Status.ONGOING
    session.save(update_fields=["status", "modified"])
    notify(
        session.student,
        Notification.Types.SESSION,
        f"{session.tutor.get_full_name()} started your session. Join now!",
        link=f"/sessions/{session.id}/room",
    )
    return session


@router.post("/{session_id}/complete/", response=SessionOut)
def complete_session(request, session_id: int, payload: CompleteIn):
    session = _get(request, session_id)
    _require_tutor_owner(request, session)
    if session.status not in TimeSlots.ACTIVE_STATUSES:
        raise ValidationError({"detail": "This session is already closed."})
    session.status = TimeSlots.Status.COMPLETED
    if payload.summary is not None:
        session.summary = payload.summary
    session.save(update_fields=["status", "summary", "modified"])
    return session
