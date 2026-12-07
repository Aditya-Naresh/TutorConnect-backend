from datetime import datetime
from typing import Any

from ninja import Schema


def file_url(field_file, context: dict | None) -> str | None:
    """Absolute URL for a stored file (local media is served relative to the API host)."""
    if not field_file:
        return None
    try:
        url = field_file.url
    except ValueError:
        return None
    request = (context or {}).get("request")
    return request.build_absolute_uri(url) if request else url


class Message(Schema):
    message: str


class ErrorOut(Schema):
    detail: str
    errors: dict[str, list[str]] | None = None


class UserMini(Schema):
    id: int
    full_name: str
    email: str
    role: str
    profile_pic: str | None = None

    @staticmethod
    def resolve_full_name(obj):
        return obj.get_full_name()

    @staticmethod
    def resolve_profile_pic(obj, context):
        return file_url(obj.profile_pic, context)


class Paged(Schema):
    items: list[Any]
    count: int


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None
