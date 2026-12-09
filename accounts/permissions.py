from django.shortcuts import get_object_or_404
from ninja.errors import HttpError

from .models import User, is_assigned

Role = User.Role
STAFF = (Role.ADMIN, Role.SALES, Role.COORDINATOR)


def has_role(user, *roles) -> bool:
    return bool(user and user.is_authenticated and not user.is_blocked and user.role in roles)


def require_role(request, *roles, message="You do not have permission to do this."):
    if not has_role(request.auth, *roles):
        raise HttpError(403, message)
    return request.auth


def get_student_or_404(student_id):
    return get_object_or_404(User, pk=student_id, role=Role.STUDENT)


def can_view_student(user, student) -> bool:
    """Who can see a student's academic record."""
    if user.role in (Role.ADMIN, Role.COORDINATOR):
        return True
    if user.role == Role.STUDENT:
        return user.id == student.id
    if user.role == Role.TUTOR:
        return is_assigned(user, student)
    return False


def require_student_access(request, student):
    if not can_view_student(request.auth, student):
        raise HttpError(403, "You do not have access to this student.")
