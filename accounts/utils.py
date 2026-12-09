import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import EmailMessage
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

logger = logging.getLogger(__name__)


def send_normal_email(data):
    email = EmailMessage(
        subject=data["email_subject"],
        body=data["email_body"],
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[data["to_email"]],
    )
    email.send(fail_silently=False)
    logger.info("Email sent to %s", data["to_email"])


def password_link(user, path="reset-password"):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return f"{settings.FRONTEND_URL}/{path}/{uid}/{token}"


def send_invite_email(user_id):
    User = get_user_model()
    user = User.objects.filter(pk=user_id).first()
    if not user:
        logger.error("Invite: user %s does not exist", user_id)
        return
    link = password_link(user, "set-password")
    body = (
        f"Hi {user.first_name},\n\n"
        f"An account has been created for you on TutorConnect as a {user.get_role_display()}.\n"
        f"Set your password using the link below to sign in:\n\n{link}\n\n"
        "This link expires in a few days. If it has, ask your administrator to resend the invite.\n\n"
        "— TutorConnect"
    )
    send_normal_email(
        {"email_subject": "Welcome to TutorConnect", "email_body": body, "to_email": user.email}
    )


def send_password_reset_email(user_id):
    User = get_user_model()
    user = User.objects.filter(pk=user_id).first()
    if not user:
        return
    link = password_link(user, "reset-password")
    body = (
        f"Hi {user.first_name},\n\nUse the link below to reset your TutorConnect password:\n\n{link}\n\n"
        "If you did not request this, you can ignore this email."
    )
    send_normal_email(
        {"email_subject": "Reset your TutorConnect password", "email_body": body, "to_email": user.email}
    )
