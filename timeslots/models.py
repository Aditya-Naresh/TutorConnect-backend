from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from accounts.models import Subject, User, is_assigned


class TimeSlots(models.Model):
    """A tuition session between a tutor and one assigned student."""

    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        ONGOING = "ONGOING", "Ongoing"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    ACTIVE_STATUSES = (Status.SCHEDULED, Status.ONGOING)

    start_time = models.DateTimeField()
    end_time = models.DateTimeField(blank=True, null=True)
    subject = models.ForeignKey(Subject, on_delete=models.SET_NULL, null=True, blank=True)
    topic = models.CharField(max_length=200, blank=True)
    summary = models.TextField(blank=True, help_text="What was covered (filled by the tutor)")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SCHEDULED, db_index=True)
    tutor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tutor_slots")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name="student_slots",
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="cancelled_slot",
    )
    cancel_reason = models.CharField(max_length=300, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    modified = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Session"
        verbose_name_plural = "Sessions"
        ordering = ["start_time"]

    def __str__(self) -> str:
        return f"{self.pk}: {self.tutor.first_name} → {self.student and self.student.first_name} @ {self.start_time:%Y-%m-%d %H:%M}"

    def overlapping(self):
        """Active sessions of the same tutor or student that overlap this one."""
        qs = TimeSlots.objects.filter(
            status__in=self.ACTIVE_STATUSES,
            start_time__lt=self.end_time,
            end_time__gt=self.start_time,
        ).exclude(pk=self.pk)
        who = models.Q(tutor=self.tutor)
        if self.student_id:
            who |= models.Q(student=self.student)
        return qs.filter(who)

    def clean(self):
        if not self.end_time and self.start_time:
            self.end_time = self.start_time + timedelta(hours=1)
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError({"end": "End time must be after start time."})
        if self.tutor.role != User.Role.TUTOR:
            raise ValidationError("Only tutors can own sessions.")
        if self.student_id:
            if self.student.role != User.Role.STUDENT:
                raise ValidationError({"student": "Sessions can only be scheduled with students."})
            if not is_assigned(self.tutor, self.student):
                raise ValidationError({"student": "This student is not assigned to you."})
        if self.subject_id and self.subject.owner_id != self.tutor_id:
            raise ValidationError({"subject": "Pick one of your own subjects."})
        if self.status in self.ACTIVE_STATUSES and self.overlapping().exists():
            raise ValidationError("This session overlaps with another session for the tutor or student.")

    def save(self, *args, **kwargs):
        if self.start_time and not self.end_time:
            self.end_time = self.start_time + timedelta(hours=1)
        super().save(*args, **kwargs)

    @property
    def duration_minutes(self):
        if self.start_time and self.end_time:
            return int((self.end_time - self.start_time).total_seconds() // 60)
        return 0
