from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from ninja import NinjaAPI
from ninja.errors import AuthenticationError, HttpError
from ninja.errors import ValidationError as NinjaValidationError

from academics.api import exams_router, notes_router, performance_router, tests_router
from accounts.api import router as accounts_router
from chat.api import router as chat_router
from fees.api import router as fees_router
from notifications.api import router as notifications_router
from timeslots.api import router as sessions_router
from useradmin.api import assignments_router, dashboard_router
from useradmin.api import router as users_router

from .auth import JWTAuth

api = NinjaAPI(
    title="TutorConnect API",
    version="2.0.0",
    description="Tuition-centre management: users & roles, sessions, tests, notes, exam papers, performance and fees.",
    auth=JWTAuth(),
    urls_namespace="api",
)

# ---------------------------------------------------------------- uniform error format
# Every error is {"detail": "<human message>", "errors": {"field": ["msg", ...]} | null}


def _error(request, status, detail, errors=None):
    return api.create_response(request, {"detail": detail, "errors": errors}, status=status)


@api.exception_handler(DjangoValidationError)
def django_validation_error(request, exc):
    if hasattr(exc, "error_dict"):
        errors = {field: [str(m) for m in msgs] for field, msgs in exc.message_dict.items()}
        if "__all__" in errors:
            errors["detail"] = errors.pop("__all__")
        first = next(iter(errors.values()))[0]
        return _error(request, 400, first, errors)
    return _error(request, 400, " ".join(exc.messages))


@api.exception_handler(NinjaValidationError)
def ninja_validation_error(request, exc):
    errors: dict[str, list[str]] = {}
    for err in exc.errors:
        loc = [str(p) for p in err.get("loc", []) if p not in ("body", "query", "path", "form", "payload", "file")]
        field = ".".join(loc) or "detail"
        message = err.get("msg", "Invalid value").removeprefix("Value error, ")
        errors.setdefault(field, []).append(message)
    field, messages = next(iter(errors.items()))
    detail = messages[0] if field == "detail" else f"{field.replace('_', ' ').capitalize()}: {messages[0]}"
    return _error(request, 400, detail, errors)


@api.exception_handler(HttpError)
def http_error(request, exc):
    return _error(request, exc.status_code, str(exc))


@api.exception_handler(AuthenticationError)
def auth_error(request, exc):
    return _error(request, 401, "Authentication required.")


@api.exception_handler(PermissionDenied)
def permission_denied(request, exc):
    return _error(request, 403, str(exc) or "You do not have permission to do this.")


@api.exception_handler(Http404)
def not_found(request, exc):
    return _error(request, 404, "Not found.")


# ---------------------------------------------------------------- routers


@api.get("/health/", auth=None, tags=["meta"])
def health(request):
    return {"status": "ok"}


api.add_router("/accounts/", accounts_router)
api.add_router("/users/", users_router)
api.add_router("/assignments/", assignments_router)
api.add_router("/dashboard/", dashboard_router)
api.add_router("/sessions/", sessions_router)
api.add_router("/tests/", tests_router)
api.add_router("/notes/", notes_router)
api.add_router("/exam-papers/", exams_router)
api.add_router("/performance/", performance_router)
api.add_router("/fees/", fees_router)
api.add_router("/notifications/", notifications_router)
api.add_router("/chat/", chat_router)
