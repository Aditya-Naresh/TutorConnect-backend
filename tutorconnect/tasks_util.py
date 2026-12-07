import logging

from django.db import transaction

logger = logging.getLogger(__name__)


def dispatch(task, *args, **kwargs):
    """Queue a Celery task after the current transaction commits.

    Falls back to running it inline if the broker is unreachable, so local
    development works without Redis/Celery.
    """

    def _send():
        try:
            task.delay(*args, **kwargs)
        except Exception as exc:  # broker down / not configured
            logger.warning("Celery unavailable (%s); running %s inline", exc, task.name)
            try:
                task.apply(args=args, kwargs=kwargs)
            except Exception:
                logger.exception("Inline execution of %s failed", task.name)

    transaction.on_commit(_send)
