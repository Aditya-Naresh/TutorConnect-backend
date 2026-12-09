from django.conf import settings
from django.db import models


class Notification(models.Model):
    class Types(models.TextChoices):
        SESSION = "SESSION", "Session"
        UPDATE = "UPDATE", "Update"
        CANCELLATION = "CANCELLATION", "Cancellation"
        TEST = "TEST", "Test"
        NOTE = "NOTE", "Note"
        EXAM = "EXAM", "Exam paper"
        FEE = "FEE", "Fee"
        ALERT = "ALERT", "Alert"
        # Legacy values kept so old rows stay valid.
        BOOKING = "BOOKING", "Booking"
        REPORT = "REPORT", "Report"

    type = models.CharField(max_length=50, choices=Types.choices)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    message = models.CharField(max_length=500)
    is_read = models.BooleanField(default=False)
    timestamp = models.DateTimeField(auto_now_add=True)
    # Relative frontend path such as /sessions/12
    link = models.CharField(max_length=300, null=True, blank=True)

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        return f"{self.pk}:{self.user_id}:{self.message}"
