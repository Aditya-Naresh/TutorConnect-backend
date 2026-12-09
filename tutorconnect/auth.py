"""JWT authentication for the Ninja API and websockets (PyJWT based).

Access tokens are short-lived; refresh tokens are rotated on every refresh
and the previous one is revoked, so a stolen refresh token stops working
as soon as the real user refreshes.
"""

import uuid
from datetime import datetime, timezone as dt_timezone

import jwt
from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from ninja.security import HttpBearer

ALGORITHM = "HS256"
ACCESS = "access"
REFRESH = "refresh"


class TokenError(Exception):
    pass


def _encode(user, kind, lifetime):
    now = timezone.now()
    payload = {
        "user_id": user.pk,
        "role": user.role,
        "type": kind,
        "jti": uuid.uuid4().hex,
        "iat": int(now.timestamp()),
        "exp": int((now + lifetime).timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SIGNING_KEY, algorithm=ALGORITHM)


def issue_tokens(user):
    return {
        "access": _encode(user, ACCESS, settings.JWT_ACCESS_LIFETIME),
        "refresh": _encode(user, REFRESH, settings.JWT_REFRESH_LIFETIME),
    }


def decode(token, expected_type):
    try:
        payload = jwt.decode(token, settings.JWT_SIGNING_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError as exc:
        raise TokenError(str(exc)) from exc
    if payload.get("type") != expected_type:
        raise TokenError("Wrong token type")
    return payload


def _active_user(user_id):
    User = get_user_model()
    return User.objects.filter(pk=user_id, is_active=True, is_blocked=False).first()


def user_from_access_token(token):
    try:
        payload = decode(token, ACCESS)
    except TokenError:
        return None
    return _active_user(payload.get("user_id"))


def _revoke_payload(payload):
    from accounts.models import RevokedToken

    RevokedToken.objects.get_or_create(
        jti=payload["jti"],
        defaults={"expires_at": datetime.fromtimestamp(payload["exp"], tz=dt_timezone.utc)},
    )


def rotate_refresh_token(token):
    """Validate a refresh token, revoke it and return a fresh token pair."""
    from accounts.models import RevokedToken

    payload = decode(token, REFRESH)
    if RevokedToken.objects.filter(jti=payload["jti"]).exists():
        raise TokenError("Token has been revoked")
    user = _active_user(payload.get("user_id"))
    if not user:
        raise TokenError("User is inactive")
    _revoke_payload(payload)
    return issue_tokens(user)


def revoke_refresh_token(token):
    try:
        _revoke_payload(decode(token, REFRESH))
    except TokenError:
        pass  # already invalid: nothing to revoke


class JWTAuth(HttpBearer):
    def authenticate(self, request, token):
        user = user_from_access_token(token)
        if user:
            request.user = user
        return user
