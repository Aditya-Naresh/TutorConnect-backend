from django.contrib.auth.models import BaseUserManager
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db.models.query import QuerySet
from django.utils.translation import gettext_lazy as _


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _clean_email(self, email):
        if not email:
            raise ValueError(_("Email is required"))
        try:
            validate_email(email)
        except ValidationError:
            raise ValidationError(_("You must provide a valid email"))
        return self.normalize_email(email).lower()

    def create_user(self, email, first_name, last_name="", password=None, **extra_fields):
        if not first_name:
            raise ValueError(_("First name is required"))
        extra_fields.setdefault("is_superuser", False)
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("role", getattr(self.model, "base_role", "STUDENT"))

        user = self.model(
            email=self._clean_email(email),
            first_name=first_name,
            last_name=last_name or "",
            **extra_fields,
        )
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email, first_name, last_name="", password=None, **extra_fields):
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_verified", True)
        extra_fields["role"] = "ADMIN"
        if extra_fields.get("is_superuser") is not True:
            raise ValueError(_("Superuser must have is_superuser=True"))
        if extra_fields.get("is_staff") is not True:
            raise ValueError(_("Superuser must have is_staff=True"))
        return self.create_user(email, first_name, last_name, password, **extra_fields)


class ProxyManager(UserManager):
    def get_queryset(self) -> QuerySet:
        return super().get_queryset().filter(role=self.model.base_role)
