"""切段點的閘道：每段結束後，交給下一段之前要先經過這裡（繼續、暫停等人審、攔下、失敗）。"""

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select

from catalyflow.audit import record_audit
from catalyflow.db.models import FlowVersion, Run
from catalyflow.db.session import session_factory
from catalyflow.flowspec.model import Block, BlockType
from catalyflow.runner import confidence, persist, rawstore
from catalyflow.runner.persist import TERMINAL_RUNS
from catalyflow.safety import guard
from catalyflow.safety.guard import GUARD_MODEL, GuardUnavailable
from catalyflow.safety.pii import mask_pii, mask_with_originals


@dataclass
class BoundaryOutcome:
    action: Literal["continue", "pause", "block", "fail"]
    text: str | None = None  # 繼續時交給下一段的文字；None 表示原樣交出
    reason: str | None = None  # 攔下或失敗的原因（會顯示給使用者）
    note: str | None = None  # 閘道積木步驟要顯示的說明，例如「信心 85，自動放行」


@dataclass
class Upstream:
    """送進人工審核的是 Agent 的回答時，評分需要的任務與原文。"""

    instructions: str
    source: str


async def check_run_input(
    run_id: uuid.UUID, text: str, *, block_id: str = "in"
) -> BoundaryOutcome:
    """文字輸入在跑第一段之前的檢查；block_id 是流程的開始積木。"""
    return await _check(run_id, block_id, "文字輸入", text) or BoundaryOutcome("continue")


async def handle_boundary(
    run_id: uuid.UUID, block: Block, text: str, *, upstream: Upstream | None = None
) -> BoundaryOutcome:
    """文件解析之後、人工審核與安全檢查積木的處理。"""
    if block.type == BlockType.APPROVAL:
        return await _approval(run_id, block, text, upstream)
    if block.type == BlockType.DOC_PARSE:
        return await _check(run_id, block.id, "文件解析後的文字", text) or BoundaryOutcome(
            "continue"
        )
    if block.type == BlockType.SAFETY:
        if block.settings.get("injection", True) is not False:
            stopped = await _check(run_id, block.id, "送進安全檢查積木的文字", text)
            if stopped is not None:
                return stopped
        if block.settings.get("mask_pii") is True:
            return BoundaryOutcome("continue", text=mask_pii(text))
    return BoundaryOutcome("continue")


async def _approval(
    run_id: uuid.UUID, block: Block, text: str, upstream: Upstream | None
) -> BoundaryOutcome:
    async with session_factory()() as session:
        row = (await session.execute(
            select(Run.trigger, Run.status).where(Run.id == run_id)
        )).one()
    trigger, status = row
    if status in TERMINAL_RUNS:  # 另一個分支已經結束這筆執行，不再送審
        return BoundaryOutcome("pause")
    if trigger == "test":  # 版本比較的測試執行沒有人審核，停下來比較就永遠不會結束
        return BoundaryOutcome("continue", note="測試執行，不送審")
    score = None
    if upstream is not None:
        score = await confidence.score_confidence(upstream.instructions, upstream.source, text)
    if not confidence.needs_review(block.settings, score):
        return BoundaryOutcome("continue", note=f"信心 {score}，自動放行")
    masked, originals = mask_with_originals(text)
    await rawstore.put_pending(run_id, block.id, text, originals)
    async with session_factory()() as session:
        persist.create_approval(
            session, run_id, block.id, masked, score, str(block.settings.get("instructions", ""))
        )
        await session.commit()
    return BoundaryOutcome("pause")


async def check_edited(run_id: uuid.UUID, block_id: str, text: str) -> BoundaryOutcome | None:
    """審核者修改後核准的內容：還原原文後再做一次提示注入檢查。"""
    return await _check(run_id, block_id, "修改後的審核內容", text)


async def _check(
    run_id: uuid.UUID, block_id: str, where: str, text: str
) -> BoundaryOutcome | None:
    """檢查提示注入；通過時回傳 None。安全模型無法使用時讓執行失敗，不放行。"""
    try:
        verdict = await guard.check_injection(text)
    except GuardUnavailable as exc:
        return BoundaryOutcome(
            "fail",
            reason=f"安全檢查無法執行：{exc}。請確認 Ollama 正在執行，並已下載 {GUARD_MODEL}。",
        )
    if verdict.allowed:
        return None
    reason = f"內容疑似提示注入，已攔下，沒有送進模型。觸發內容：{verdict.excerpt}"
    async with session_factory()() as session:
        flow_id = await session.scalar(
            select(FlowVersion.flow_id)
            .join(Run, Run.flow_version_id == FlowVersion.id)
            .where(Run.id == run_id)
        )
        await record_audit(
            session,
            "security_block",
            summary=f"{where}疑似提示注入，已攔下。",
            run_id=run_id,
            flow_id=flow_id,
            detail={"block_id": block_id, "source": verdict.source, "excerpt": verdict.excerpt},
        )
        await session.commit()
    return BoundaryOutcome("block", reason=reason)
