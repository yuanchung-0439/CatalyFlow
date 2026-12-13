import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from catalyflow.api.runs import Session
from catalyflow.db.models import Notification, utcnow
from catalyflow.notify import mark_read

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    kind: str
    title: str
    body: str
    link: str
    read_at: datetime | None


@router.get("")
async def list_notifications(session: Session, unread: bool = False) -> list[NotificationOut]:
    query = select(Notification).order_by(Notification.created_at.desc(), Notification.id.desc())
    if unread:
        query = query.where(Notification.read_at.is_(None))
    rows = await session.scalars(query)
    return [NotificationOut.model_validate(row) for row in rows]


@router.post("/read-all")
async def read_all_notifications(session: Session) -> dict[str, bool]:
    await mark_read(session, utcnow())
    await session.commit()
    return {"ok": True}


@router.post("/{notification_id}/read")
async def read_notification(notification_id: uuid.UUID, session: Session) -> NotificationOut:
    row = await mark_read(session, utcnow(), notification_id)
    if row is None:
        raise HTTPException(404, "找不到這則通知，請重新整理通知列表後再選擇。")
    await session.commit()
    return NotificationOut.model_validate(row)
