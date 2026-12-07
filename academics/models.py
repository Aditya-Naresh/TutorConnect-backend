from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models

from accounts.models import User, _delete_file

DOCUMENT_EXTENSIONS = ["pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "txt", "jpg", "jpeg", "png", "webp"]
EXAM_EXTENSIONS = ["pdf", "jpg", "jpeg", "png", "webp"]


class Test(models.Model):
    """A short quiz a tutor sets after a session to check the student's grasp of the topic."""

    session = models.ForeignKey(
        "timeslots.TimeSlots",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tests",
    )
    tutor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tests_created")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tests_assigned")
    title = models.CharField(max_length=200)
    subject = models.CharField(max_length=100, blank=True)
    topic = models.CharField(max_length=200, blank=True)
    instructions = models.TextField(blank=True)
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    is_published = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    @property
    def max_score(self):
        return sum(q.marks for q in self.questions.all())


class Question(models.Model):
    test = models.ForeignKey(Test, on_delete=models.CASCADE, related_name="questions")
    text = models.TextField()
    options = models.JSONField(help_text="List of answer option strings")
    correct_option = models.PositiveSmallIntegerField(help_text="Index into options")
    marks = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])
    explanation = models.TextField(blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]

    def clean(self):
        if not isinstance(self.options, list) or len(self.options) < 2:
            raise ValidationError({"options": "Provide at least two options."})
        if self.correct_option >= len(self.options):
            raise ValidationError({"correct_option": "Correct option is out of range."})

    def __str__(self):
        return self.text[:60]


class TestAttempt(models.Model):
    test = models.ForeignKey(Test, on_delete=models.CASCADE, related_name="attempts")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="test_attempts")
    answers = models.JSONField(default=dict, help_text="{question_id: chosen option index}")
    score = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    max_score = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    started_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-submitted_at"]
        constraints = [models.UniqueConstraint(fields=["test", "student"], name="one_attempt_per_test")]

    @property
    def percentage(self):
        if not self.max_score:
            return None
        return round(float(self.score) / float(self.max_score) * 100, 2)

    def __str__(self):
        return f"{self.student} – {self.test}"


class Note(models.Model):
    """Study material shared to students' dashboards."""

    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notes_authored")
    students = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="notes_received", blank=True)
    session = models.ForeignKey(
        "timeslots.TimeSlots", on_delete=models.SET_NULL, null=True, blank=True, related_name="notes"
    )
    title = models.CharField(max_length=200)
    subject = models.CharField(max_length=100, blank=True)
    body = models.TextField(blank=True)
    link = models.URLField(blank=True)
    file = models.FileField(
        upload_to="notes/",
        null=True,
        blank=True,
        validators=[FileExtensionValidator(DOCUMENT_EXTENSIONS)],
    )
    is_pinned = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_pinned", "-created_at"]

    def delete(self, *args, **kwargs):
        _delete_file(self.file)
        return super().delete(*args, **kwargs)

    def __str__(self):
        return self.title


class ExamPaper(models.Model):
    """A school exam paper uploaded by the student; reviewed by a tutor or coordinator."""

    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Awaiting review"
        REVIEWED = "REVIEWED", "Reviewed"

    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="exam_papers")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    subject = models.CharField(max_length=100)
    exam_name = models.CharField(max_length=200, help_text="e.g. Mid-term, Unit test 2")
    exam_date = models.DateField()
    file = models.FileField(upload_to="exam_papers/", validators=[FileExtensionValidator(EXAM_EXTENSIONS)])
    marks_obtained = models.DecimalField(max_digits=6, decimal_places=2, validators=[MinValueValidator(0)])
    max_marks = models.DecimalField(max_digits=6, decimal_places=2, validators=[MinValueValidator(1)])
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SUBMITTED, db_index=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-exam_date", "-created_at"]

    def clean(self):
        if self.marks_obtained is not None and self.max_marks and self.marks_obtained > self.max_marks:
            raise ValidationError({"marks_obtained": "Marks obtained cannot exceed maximum marks."})
        if self.student_id and self.student.role != User.Role.STUDENT:
            raise ValidationError({"student": "Exam papers belong to students."})

    @property
    def percentage(self):
        if not self.max_marks:
            return None
        return round(float(self.marks_obtained) / float(self.max_marks) * 100, 2)

    def delete(self, *args, **kwargs):
        _delete_file(self.file)
        return super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.student} – {self.subject} {self.exam_name}"
