"""主控台通知的寫入入口。"""

import uuid
from datetime import datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.db.models import Notification
from catalyflow.safety.pii import mask_pii


def _mask_link(link: str) -> str:
    # 執行連結中的 UUID 是結構化識別碼，避免數字片段被當成電話號碼。
    if link.startswith("/runs/"):
        try:
            run_id = uuid.UUID(link.removeprefix("/runs/"))
        except ValueError:
            pass
        else:
            if link == f"/runs/{run_id}":
                return link
    return mask_pii(link)


async def notify(
    session: AsyncSession,
    kind: str,
    title: str,
    body: str,
    link: str,
    *,
    now: datetime | None = None,
) -> None:
    session.add(
        Notification(
            kind=mask_pii(kind),
            title=mask_pii(title),
            body=mask_pii(body),
            link=_mask_link(link),
            created_at=now,
        )
    )
    await session.flush()


async def mark_read(
    session: AsyncSession, now: datetime, notification_id: uuid.UUID | None = None
) -> Notification | None:
    query = update(Notification).where(Notification.read_at.is_(None)).values(read_at=now)
    if notification_id is None:
        await session.execute(query)
        return None
    await session.execute(query.where(Notification.id == notification_id))
    return await session.get(Notification, notification_id)
