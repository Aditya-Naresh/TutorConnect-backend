import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tutorconnect.settings")

app = Celery("tutorconnect")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
