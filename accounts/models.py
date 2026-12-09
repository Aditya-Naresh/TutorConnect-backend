from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from phonenumber_field.modelfields import PhoneNumberField

from .managers import ProxyManager, UserManager


def _delete_file(field_file):
    """Remove a stored file through its storage backend (works for local and Azure)."""
    if field_file and field_file.name:
        try:
            field_file.storage.delete(field_file.name)
        except Exception:  # pragma: no cover - storage outages must not block saves
            pass


class User(AbstractBaseUser, PermissionsMixin):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        SALES = "SALES", "Sales"
        TUTOR = "TUTOR", "Tutor"
        COORDINATOR = "COORDINATOR", "Coordinator"
        STUDENT = "STUDENT", "Student"

    STAFF_ROLES = (Role.ADMIN, Role.SALES, Role.COORDINATOR)

    base_role = Role.ADMIN

    role = models.CharField(max_length=50, choices=Role.choices, default=base_role)
    email = models.EmailField(max_length=255, unique=True, verbose_name=_("Email Address"))
    first_name = models.CharField(max_length=100, verbose_name=_("First Name"))
    last_name = models.CharField(max_length=100, blank=True, verbose_name=_("Last Name"))
    profile_pic = models.ImageField(
        upload_to="profile_pictures/",
        null=True,
        blank=True,
        validators=[FileExtensionValidator(["jpg", "jpeg", "png", "webp"])],
    )
    phone_number = PhoneNumberField(
        null=True,
        blank=True,
        unique=True,
        default=None,
        verbose_name=_("Phone Number"),
    )
    created_by = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_users",
    )
    is_staff = models.BooleanField(default=False)
    is_superuser = models.BooleanField(default=False)
    # True once the user has set their own password from the invite email.
    is_verified = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    is_blocked = models.BooleanField(default=False)
    date_joined = models.DateTimeField(auto_now_add=True)
    last_login = models.DateTimeField(null=True, blank=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    objects = UserManager()

    class Meta:
        ordering = ["first_name", "last_name"]

    def __str__(self) -> str:
        return f"{self.get_full_name()} <{self.email}>"

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_short_name(self):
        return self.first_name

    @property
    def full_name(self):
        return self.get_full_name()

    def save(self, *args, **kwargs):
        if self.pk:
            old = User.objects.filter(pk=self.pk).only("profile_pic").first()
            if old and old.profile_pic and old.profile_pic != self.profile_pic:
                _delete_file(old.profile_pic)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        _delete_file(self.profile_pic)
        return super().delete(*args, **kwargs)


class RevokedToken(models.Model):
    """Refresh tokens that were logged out or rotated (by their JWT id)."""

    jti = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField(db_index=True)
    revoked_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.jti


class Student(User):
    base_role = User.Role.STUDENT
    objects = ProxyManager()

    class Meta:
        proxy = True


class Tutor(User):
    base_role = User.Role.TUTOR
    objects = ProxyManager()

    class Meta:
        proxy = True


class StudentProfile(models.Model):
    """Academic and family details for a student, plus their cached performance."""

    class Category(models.TextChoices):
        EXCELLENT = "EXCELLENT", "Excellent"
        GOOD = "GOOD", "Good"
        AVERAGE = "AVERAGE", "Average"
        NEEDS_ATTENTION = "NEEDS_ATTENTION", "Needs attention"
        NOT_ASSESSED = "NOT_ASSESSED", "Not assessed"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="student_profile",
        limit_choices_to={"role": User.Role.STUDENT},
    )
    grade = models.CharField(max_length=50, blank=True, help_text="Class / grade, e.g. 'Grade 10'")
    school = models.CharField(max_length=200, blank=True)
    board = models.CharField(max_length=100, blank=True, help_text="CBSE, ICSE, State board…")
    parent_name = models.CharField(max_length=200, blank=True)
    parent_phone = models.CharField(max_length=20, blank=True)
    parent_email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    monthly_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        validators=[MinValueValidator(0)],
    )
    notes = models.TextField(blank=True, help_text="Internal notes from sales / coordinators")

    # Cached by academics.performance.recompute_student_performance()
    performance_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    category = models.CharField(
        max_length=20,
        choices=Category.choices,
        default=Category.NOT_ASSESSED,
        db_index=True,
    )
    performance_updated_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"Profile of {self.user.get_full_name()}"


class Subject(models.Model):
    """A subject a tutor teaches."""

    name = models.CharField(max_length=100)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="subjects",
        on_delete=models.CASCADE,
        limit_choices_to={"role": User.Role.TUTOR},
    )
    slug = models.SlugField(max_length=150, unique=True, blank=True, null=True)

    class Meta:
        unique_together = ("owner", "slug")
        ordering = ["name"]

    def save(self, *args, **kwargs):
        if self.owner.role != User.Role.TUTOR:
            raise ValueError("Only tutors can be assigned subjects")
        if not self.slug:
            self.slug = slugify(f"{self.owner_id}-{self.name}")
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.name


class TutorAssignment(models.Model):
    """Links a student to a tutor (optionally for one subject). Created by Sales/Admin."""

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tutor_assignments",
        limit_choices_to={"role": User.Role.STUDENT},
    )
    tutor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="student_assignments",
        limit_choices_to={"role": User.Role.TUTOR},
    )
    subject = models.ForeignKey(Subject, on_delete=models.SET_NULL, null=True, blank=True)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "tutor", "subject"],
                name="unique_tutor_assignment",
            )
        ]

    def __str__(self) -> str:
        return f"{self.student} ↔ {self.tutor}"


class Certification(models.Model):
    title = models.CharField(max_length=100)
    file = models.FileField(upload_to="certifications/", validators=[FileExtensionValidator(["pdf"])])
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        limit_choices_to={"role": User.Role.TUTOR},
    )
    slug = models.SlugField(max_length=150, unique=True, blank=True, null=True)
    reupload = models.BooleanField(default=False)

    def save(self, *args, **kwargs):
        if self.owner.role != User.Role.TUTOR:
            raise ValueError("Only tutors can upload certifications")
        if not self.slug:
            self.slug = slugify(f"{self.owner_id}-{self.title}")
        if self.pk:
            old = Certification.objects.filter(pk=self.pk).only("file").first()
            if old and old.file and old.file != self.file:
                _delete_file(old.file)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        _delete_file(self.file)
        return super().delete(*args, **kwargs)

    def __str__(self) -> str:
        return self.title


def tutors_of(student):
    return User.objects.filter(
        student_assignments__student=student,
        student_assignments__is_active=True,
    ).distinct()


def students_of(tutor):
    return User.objects.filter(
        tutor_assignments__tutor=tutor,
        tutor_assignments__is_active=True,
    ).distinct()


def is_assigned(tutor, student) -> bool:
    return TutorAssignment.objects.filter(tutor=tutor, student=student, is_active=True).exists()
