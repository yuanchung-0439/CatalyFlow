"""審計紀錄：安全攔截、審核決定、版本上線、排程變更、重試失敗（設計文件 9.5）。

record_audit 是寫入審計紀錄的唯一入口，所有字串都先遮罩個資。
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.db.models import AuditEvent
from catalyflow.safety.pii import mask_pii

AUDIT_KINDS = (
    "security_block",
    "approval_decision",
    "version_promoted",
    "schedule_changed",
    "retry_exhausted",
)
ACTORS = ("system", "console", "scheduler")

__all__ = ["ACTORS", "AUDIT_KINDS", "AuditEvent", "record_audit"]


def _mask(value: Any) -> Any:
    if isinstance(value, str):
        return mask_pii(value)
    if isinstance(value, dict):
        return {key: _mask(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask(item) for item in value]
    return value


async def record_audit(
    session: AsyncSession,
    kind: str,
    *,
    summary: str,
    run_id: uuid.UUID | None = None,
    flow_id: uuid.UUID | None = None,
    actor: str = "system",
    detail: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> None:
    if kind not in AUDIT_KINDS:
        raise ValueError(f"未知的審計類型：{kind}")
    if actor not in ACTORS:
        raise ValueError(f"未知的操作來源：{actor}")
    session.add(
        AuditEvent(
            kind=kind,
            created_at=now,
            run_id=run_id,
            flow_id=flow_id,
            actor=actor,
            summary=mask_pii(summary),
            detail=_mask(detail or {}),
        )
    )
    await session.flush()
