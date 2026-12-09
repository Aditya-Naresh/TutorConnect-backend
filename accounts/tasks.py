import logging

from celery import shared_task

from .utils import send_invite_email, send_password_reset_email

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def send_invite_email_task(self, user_id):
    try:
        send_invite_email(user_id)
    except Exception as exc:
        logger.error("Invite email to user %s failed: %s", user_id, exc)
        raise self.retry(exc=exc)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def send_password_reset_task(self, user_id):
    try:
        send_password_reset_email(user_id)
    except Exception as exc:
        logger.error("Reset email to user %s failed: %s", user_id, exc)
        raise self.retry(exc=exc)
