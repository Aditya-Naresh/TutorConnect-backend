from datetime import date, datetime, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import Field, Query, Router, Schema
from ninja.errors import HttpError
from ninja.pagination import PageNumberPagination, paginate

from accounts.models import User
from accounts.permissions import Role, get_student_or_404, require_role
from notifications.models import Notification
from notifications.utils import notify
from tutorconnect.schemas import Message, UserMini

from .models import FeeDueDateChange, FeeRecord

router = Router(tags=["fees"])

MANAGERS = (Role.ADMIN, Role.COORDINATOR)


# ---------------------------------------------------------------- schemas


class DueDateChangeOut(Schema):
    id: int
    previous_date: date
    new_date: date
    reason: str
    changed_by: UserMini | None
    changed_at: datetime


class FeeOut(Schema):
    id: int
    student: UserMini
    student_grade: str
    title: str
    amount: Decimal
    due_date: date
    original_due_date: date
    status: str
    is_overdue: bool
    days_overdue: int
    flip_count: int
    paid_on: date | None
    paid_amount: Decimal | None
    payment_mode: str
    reference: str
    notes: str
    created_at: datetime

    @staticmethod
    def resolve_student_grade(obj):
        profile = getattr(obj.student, "student_profile", None)
        return profile.grade if profile else ""

    @staticmethod
    def resolve_flip_count(obj):
        return obj.flips if hasattr(obj, "flips") else obj.flip_count


class FeeDetailOut(FeeOut):
    due_date_changes: list[DueDateChangeOut]

    @staticmethod
    def resolve_due_date_changes(obj):
        return obj.due_date_changes.select_related("changed_by")


class FeeIn(Schema):
    student: int
    title: str = Field(..., min_length=1, max_length=200)
    amount: Decimal = Field(..., ge=0)
    due_date: date
    notes: str = ""


class FeePatch(Schema):
    title: str | None = Field(None, min_length=1, max_length=200)
    amount: Decimal | None = Field(None, ge=0)
    notes: str | None = None
    status: str | None = None  # only PENDING / WAIVED here; use mark-paid for payments


class FlipIn(Schema):
    new_date: date
    reason: str = Field(..., min_length=3, max_length=300)


class MarkPaidIn(Schema):
    paid_on: date | None = None
    paid_amount: Decimal | None = Field(None, ge=0)
    payment_mode: FeeRecord.PaymentMode = FeeRecord.PaymentMode.CASH
    reference: str = ""


class GenerateIn(Schema):
    title: str = Field(..., min_length=1, max_length=200, description="e.g. 'January 2027 tuition'")
    due_date: date
    student_ids: list[int] | None = None  # default: all active students with a monthly fee


class GenerateOut(Schema):
    created: int
    skipped: int


class FeeFilters(Schema):
    status: str | None = Field(None, description="PENDING, PAID, WAIVED, OVERDUE, DUE_SOON")
    student: int | None = None
    search: str | None = None
    due_from: date | None = None
    due_to: date | None = None


class FeeSummary(Schema):
    total_outstanding: Decimal
    overdue_amount: Decimal
    overdue_count: int
    due_this_week_amount: Decimal
    due_this_week_count: int
    collected_this_month: Decimal
    pending_count: int
    students_with_overdue: int


# ---------------------------------------------------------------- helpers


def _base_qs():
    return FeeRecord.objects.select_related("student", "student__student_profile").annotate(
        flips=Count("due_date_changes")
    )


def _visible(request):
    user = request.auth
    if user.role in MANAGERS:
        return _base_qs()
    if user.role == Role.STUDENT:
        return _base_qs().filter(student=user)
    raise HttpError(403, "You do not have access to fee records.")


def _apply_filters(qs, f: FeeFilters):
    today = timezone.localdate()
    if f.status:
        status = f.status.upper()
        if status == "OVERDUE":
            qs = qs.filter(status=FeeRecord.Status.PENDING, due_date__lt=today)
        elif status == "DUE_SOON":
            qs = qs.filter(status=FeeRecord.Status.PENDING, due_date__gte=today, due_date__lte=today + timedelta(days=7))
        else:
            qs = qs.filter(status=status)
    if f.student:
        qs = qs.filter(student_id=f.student)
    if f.search:
        s = f.search.strip()
        qs = qs.filter(
            Q(student__first_name__icontains=s)
            | Q(student__last_name__icontains=s)
            | Q(student__email__icontains=s)
            | Q(title__icontains=s)
        )
    if f.due_from:
        qs = qs.filter(due_date__gte=f.due_from)
    if f.due_to:
        qs = qs.filter(due_date__lte=f.due_to)
    return qs


def _get_managed_fee(request, fee_id):
    require_role(request, *MANAGERS)
    return get_object_or_404(_base_qs(), pk=fee_id)


def fee_summary(qs=None):
    qs = qs if qs is not None else FeeRecord.objects.all()
    today = timezone.localdate()
    pending = qs.filter(status=FeeRecord.Status.PENDING)
    overdue = pending.filter(due_date__lt=today)
    week = pending.filter(due_date__gte=today, due_date__lte=today + timedelta(days=7))
    collected = qs.filter(
        status=FeeRecord.Status.PAID, paid_on__year=today.year, paid_on__month=today.month
    ).aggregate(total=Sum("paid_amount"))["total"]
    zero = Decimal("0")
    return {
        "total_outstanding": pending.aggregate(t=Sum("amount"))["t"] or zero,
        "overdue_amount": overdue.aggregate(t=Sum("amount"))["t"] or zero,
        "overdue_count": overdue.count(),
        "due_this_week_amount": week.aggregate(t=Sum("amount"))["t"] or zero,
        "due_this_week_count": week.count(),
        "collected_this_month": collected or zero,
        "pending_count": pending.count(),
        "students_with_overdue": overdue.values("student").distinct().count(),
    }


# ---------------------------------------------------------------- endpoints


@router.get("/", response=list[FeeOut])
@paginate(PageNumberPagination)
def list_fees(request, filters: Query[FeeFilters]):
    return _apply_filters(_visible(request), filters).order_by("due_date", "id")


@router.get("/summary/", response=FeeSummary)
def summary(request):
    require_role(request, *MANAGERS)
    return fee_summary()


@router.post("/", response={201: FeeDetailOut})
def create_fee(request, payload: FeeIn):
    user = require_role(request, *MANAGERS)
    student = get_student_or_404(payload.student)
    fee = FeeRecord.objects.create(
        student=student,
        title=payload.title.strip(),
        amount=payload.amount,
        due_date=payload.due_date,
        notes=payload.notes,
        created_by=user,
    )
    notify(
        student,
        Notification.Types.FEE,
        f"New fee: {fee.title} – ₹{fee.amount} due on {fee.due_date:%d %b %Y}",
        link="/fees",
    )
    return 201, _base_qs().get(pk=fee.pk)


@router.post("/generate/", response=GenerateOut)
def generate(request, payload: GenerateIn):
    """Create one fee per student from their monthly fee (skips duplicates by title)."""
    user = require_role(request, *MANAGERS)
    students = User.objects.filter(role=Role.STUDENT, is_blocked=False).select_related("student_profile")
    if payload.student_ids:
        students = students.filter(pk__in=payload.student_ids)
    else:
        students = students.filter(student_profile__monthly_fee__gt=0)
    created = skipped = 0
    with transaction.atomic():
        for student in students:
            amount = student.student_profile.monthly_fee
            if not amount or FeeRecord.objects.filter(student=student, title__iexact=payload.title).exists():
                skipped += 1
                continue
            FeeRecord.objects.create(
                student=student, title=payload.title, amount=amount, due_date=payload.due_date, created_by=user
            )
            created += 1
    return {"created": created, "skipped": skipped}


@router.get("/{fee_id}/", response=FeeDetailOut)
def get_fee(request, fee_id: int):
    return get_object_or_404(_visible(request), pk=fee_id)


@router.patch("/{fee_id}/", response=FeeDetailOut)
def update_fee(request, fee_id: int, payload: FeePatch):
    fee = _get_managed_fee(request, fee_id)
    data = payload.dict(exclude_unset=True)
    if "status" in data:
        if data["status"] not in (FeeRecord.Status.PENDING, FeeRecord.Status.WAIVED):
            raise ValidationError({"status": "Use 'mark paid' to record a payment."})
        if data["status"] == FeeRecord.Status.PENDING:
            fee.paid_on = fee.paid_amount = None
            fee.payment_mode = fee.reference = ""
    for key, value in data.items():
        setattr(fee, key, value)
    fee.save()
    return _base_qs().get(pk=fee.pk)


@router.delete("/{fee_id}/", response={204: None})
def delete_fee(request, fee_id: int):
    _get_managed_fee(request, fee_id).delete()
    return 204, None


@router.post("/{fee_id}/flip-due-date/", response=FeeDetailOut)
def flip_due_date(request, fee_id: int, payload: FlipIn):
    """Move (extend or bring forward) a pending fee's due date, keeping an audit trail."""
    fee = _get_managed_fee(request, fee_id)
    if fee.status != FeeRecord.Status.PENDING:
        raise ValidationError({"detail": "Only pending fees can have their due date changed."})
    if payload.new_date == fee.due_date:
        raise ValidationError({"new_date": "The new due date is the same as the current one."})
    with transaction.atomic():
        FeeDueDateChange.objects.create(
            fee=fee,
            previous_date=fee.due_date,
            new_date=payload.new_date,
            reason=payload.reason.strip(),
            changed_by=request.auth,
        )
        fee.due_date = payload.new_date
        fee.save(update_fields=["due_date", "updated_at"])
    notify(
        fee.student,
        Notification.Types.FEE,
        f"Due date for '{fee.title}' moved to {fee.due_date:%d %b %Y}",
        link="/fees",
    )
    return _base_qs().get(pk=fee.pk)


@router.post("/{fee_id}/mark-paid/", response=FeeDetailOut)
def mark_paid(request, fee_id: int, payload: MarkPaidIn):
    fee = _get_managed_fee(request, fee_id)
    if fee.status == FeeRecord.Status.PAID:
        raise ValidationError({"detail": "This fee is already marked as paid."})
    fee.status = FeeRecord.Status.PAID
    fee.paid_on = payload.paid_on or timezone.localdate()
    fee.paid_amount = payload.paid_amount if payload.paid_amount is not None else fee.amount
    fee.payment_mode = payload.payment_mode
    fee.reference = payload.reference.strip()
    fee.save()
    notify(
        fee.student,
        Notification.Types.FEE,
        f"Payment of ₹{fee.paid_amount} received for '{fee.title}'. Thank you!",
        link="/fees",
    )
    return _base_qs().get(pk=fee.pk)


@router.post("/{fee_id}/send-reminder/", response=Message)
def send_reminder(request, fee_id: int):
    fee = _get_managed_fee(request, fee_id)
    if fee.status != FeeRecord.Status.PENDING:
        raise ValidationError({"detail": "Only pending fees need reminders."})
    state = f"was due on {fee.due_date:%d %b %Y}" if fee.is_overdue else f"is due on {fee.due_date:%d %b %Y}"
    notify(fee.student, Notification.Types.FEE, f"Reminder: '{fee.title}' (₹{fee.amount}) {state}.", link="/fees")
    return {"message": "Reminder sent."}
