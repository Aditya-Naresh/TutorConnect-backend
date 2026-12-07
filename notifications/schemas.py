from datetime import datetime

from ninja import Schema


class NotificationOut(Schema):
    id: int
    type: str
    message: str
    is_read: bool
    timestamp: datetime
    link: str | None


def serialize(notification) -> dict:
    return NotificationOut.from_orm(notification).model_dump(mode="json")
