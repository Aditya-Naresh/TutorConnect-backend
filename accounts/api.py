from django.contrib.auth import password_validation
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from ninja import File, Form, Router, Schema, UploadedFile
from ninja.errors import HttpError
from ninja.throttling import AnonRateThrottle

from tutorconnect.auth import TokenError, issue_tokens, revoke_refresh_token, rotate_refresh_token
from tutorconnect.schemas import Message
from tutorconnect.tasks_util import dispatch

from .models import Certification, Subject, User
from .permissions import Role, require_role
from .schemas import (
    CertificationOut,
    ChangePasswordIn,
    ForgotPasswordIn,
    LoginIn,
    LoginOut,
    MeOut,
    RefreshIn,
    SetPasswordIn,
    SubjectIn,
    SubjectOut,
    TokenPair,
)
from .tasks import send_password_reset_task

router = Router(tags=["accounts"])
auth_throttle = [AnonRateThrottle("10/m")]


# ---------------------------------------------------------------- auth


@router.post("/login/", response=LoginOut, auth=None, throttle=auth_throttle)
def login(request, payload: LoginIn):
    user = User.objects.filter(email__iexact=payload.email.strip()).first()
    # Same message for unknown email and wrong password, to avoid account enumeration.
    if not user or not user.check_password(payload.password):
        raise HttpError(401, "Invalid email or password.")
    if user.is_blocked or not user.is_active:
        raise HttpError(403, "Your account is blocked. Please contact the administrator.")
    user.last_login = timezone.now()
    user.save(update_fields=["last_login"])
    return {**issue_tokens(user), "user": user}


@router.post("/token/refresh/", response=TokenPair, auth=None, throttle=auth_throttle)
def refresh(request, payload: RefreshIn):
    try:
        return rotate_refresh_token(payload.refresh)
    except TokenError:
        raise HttpError(401, "Session expired. Please sign in again.")


@router.post("/logout/", response={204: None})
def logout(request, payload: RefreshIn):
    revoke_refresh_token(payload.refresh)
    return 204, None


@router.post("/forgot-password/", response=Message, auth=None, throttle=auth_throttle)
def forgot_password(request, payload: ForgotPasswordIn):
    user = User.objects.filter(email__iexact=payload.email, is_blocked=False).first()
    if user:
        dispatch(send_password_reset_task, user.pk)
    # Always the same response so the endpoint can't be used to discover accounts.
    return {"message": "If an account exists for this email, a reset link has been sent."}


@router.post("/set-password/", response=Message, auth=None, throttle=auth_throttle)
def set_password(request, payload: SetPasswordIn):
    """Completes both invite (first password) and password-reset links."""
    if payload.password != payload.confirm_password:
        raise ValidationError({"confirm_password": "Passwords do not match."})
    try:
        user = User.objects.get(pk=force_str(urlsafe_base64_decode(payload.uidb64)))
    except (User.DoesNotExist, ValueError, TypeError, OverflowError):
        raise HttpError(400, "This link is invalid.")
    if not default_token_generator.check_token(user, payload.token):
        raise HttpError(400, "This link is invalid or has expired.")
    try:
        password_validation.validate_password(payload.password, user)
    except ValidationError as exc:
        raise ValidationError({"password": exc.messages})
    user.set_password(payload.password)
    user.is_verified = True
    user.save(update_fields=["password", "is_verified"])
    return {"message": "Password set. You can now sign in."}


# ---------------------------------------------------------------- me


class MePatch(Schema):
    first_name: str | None = None
    last_name: str | None = None
    phone_number: str | None = None
    remove_profile_pic: bool = False


@router.get("/me/", response=MeOut)
def me(request):
    return request.auth


@router.patch("/me/", response=MeOut)
def update_me(request, payload: Form[MePatch], profile_pic: File[UploadedFile] = None):
    user = request.auth
    data = payload.dict(exclude_unset=True)
    for field in ("first_name", "last_name"):
        if data.get(field) is not None:
            setattr(user, field, data[field].strip())
    if "phone_number" in data:
        user.phone_number = (data["phone_number"] or "").strip() or None
    if profile_pic is not None:
        user.profile_pic = profile_pic
    elif payload.remove_profile_pic:
        user.profile_pic = None
    user.full_clean(exclude=["password"])
    user.save()
    return user


@router.post("/me/change-password/", response=Message)
def change_password(request, payload: ChangePasswordIn):
    user = request.auth
    if not user.check_password(payload.current_password):
        raise ValidationError({"current_password": "Current password is incorrect."})
    try:
        password_validation.validate_password(payload.new_password, user)
    except ValidationError as exc:
        raise ValidationError({"new_password": exc.messages})
    user.set_password(payload.new_password)
    user.save(update_fields=["password"])
    return {"message": "Password updated."}


# ---------------------------------------------------------------- tutor subjects & certificates


@router.get("/subjects/", response=list[SubjectOut])
def list_subjects(request):
    require_role(request, Role.TUTOR)
    return Subject.objects.filter(owner=request.auth)


def _check_subject_name(owner, name, exclude_pk=None):
    if Subject.objects.filter(owner=owner, name__iexact=name).exclude(pk=exclude_pk).exists():
        raise ValidationError({"name": "You already teach this subject."})


@router.post("/subjects/", response={201: SubjectOut})
def create_subject(request, payload: SubjectIn):
    tutor = require_role(request, Role.TUTOR)
    name = payload.name.strip()
    _check_subject_name(tutor, name)
    return 201, Subject.objects.create(owner=tutor, name=name)


@router.patch("/subjects/{subject_id}/", response=SubjectOut)
def rename_subject(request, subject_id: int, payload: SubjectIn):
    tutor = require_role(request, Role.TUTOR)
    subject = get_object_or_404(Subject, pk=subject_id, owner=tutor)
    subject.name = payload.name.strip()
    _check_subject_name(tutor, subject.name, subject.pk)
    subject.save(update_fields=["name"])
    return subject


@router.delete("/subjects/{subject_id}/", response={204: None})
def delete_subject(request, subject_id: int):
    tutor = require_role(request, Role.TUTOR)
    get_object_or_404(Subject, pk=subject_id, owner=tutor).delete()
    return 204, None


@router.get("/certificates/", response=list[CertificationOut])
def list_certificates(request):
    require_role(request, Role.TUTOR)
    return Certification.objects.filter(owner=request.auth)


@router.post("/certificates/", response={201: CertificationOut})
def upload_certificate(request, title: Form[str], file: File[UploadedFile]):
    tutor = require_role(request, Role.TUTOR)
    title = title.strip()
    if not title:
        raise ValidationError({"title": "Title is required."})
    if Certification.objects.filter(owner=tutor, title__iexact=title).exists():
        raise ValidationError({"title": "A certification with this title already exists."})
    cert = Certification(owner=tutor, title=title, file=file)
    cert.full_clean()
    cert.save()
    return 201, cert


@router.delete("/certificates/{cert_id}/", response={204: None})
def delete_certificate(request, cert_id: int):
    tutor = require_role(request, Role.TUTOR)
    get_object_or_404(Certification, pk=cert_id, owner=tutor).delete()
    return 204, None

