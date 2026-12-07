from accounts.models import User, is_assigned

Role = User.Role
OPEN_ROLES = (Role.ADMIN, Role.COORDINATOR)  # may chat with anyone


def can_chat(a, b) -> bool:
    if not a or not b or a.pk == b.pk or a.is_blocked or b.is_blocked:
        return False
    roles = {a.role, b.role}
    if roles & set(OPEN_ROLES):
        return True
    if Role.SALES in roles:
        return roles <= {Role.SALES, Role.STUDENT}
    if roles == {Role.TUTOR, Role.STUDENT}:
        tutor, student = (a, b) if a.role == Role.TUTOR else (b, a)
        return is_assigned(tutor, student)
    return False


def default_contacts(user):
    """People a user can start a conversation with without searching."""
    staff = User.objects.filter(role__in=OPEN_ROLES, is_blocked=False).exclude(pk=user.pk)
    if user.role == Role.STUDENT:
        tutors = User.objects.filter(student_assignments__student=user, student_assignments__is_active=True)
        return (tutors | staff).distinct()
    if user.role == Role.TUTOR:
        students = User.objects.filter(tutor_assignments__tutor=user, tutor_assignments__is_active=True)
        return (students | staff).distinct()
    if user.role == Role.SALES:
        return staff
    # Admins and coordinators can message anyone; show the rest of the staff by
    # default and let them search for students and tutors.
    return User.objects.filter(role__in=(*OPEN_ROLES, Role.SALES), is_blocked=False).exclude(pk=user.pk)
