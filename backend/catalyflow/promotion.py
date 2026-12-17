"""上線版：排程與 Webhook 只執行上線版；換版前要先在測試集上跟目前上線版比較過。"""

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.audit import record_audit
from catalyflow.db.models import Comparison, Flow, FlowVersion, TestSet, VersionPromotion
from catalyflow.safety.pii import mask_pii

CheckCode = Literal[
    "ok", "first_version", "no_test_sets", "needs_comparison", "incomplete", "regression"
]


@dataclass
class PromotionCheck:
    allowed: bool
    code: CheckCode
    message: str
    comparison_id: uuid.UUID | None = None
    test_set_id: uuid.UUID | None = None


async def promotion_check(
    session: AsyncSession, flow: Flow, candidate: FlowVersion
) -> PromotionCheck:
    live = await session.get(FlowVersion, flow.live_version_id) if flow.live_version_id else None
    if live is None:
        return PromotionCheck(True, "first_version", "這個流程還沒有上線版，可以直接上線。")
    gate = await session.get(TestSet, flow.gate_test_set_id) if flow.gate_test_set_id else None
    if gate is None:
        gate = await session.scalar(
            select(TestSet)
            .where(TestSet.flow_id == flow.id)
            .order_by(TestSet.created_at.desc())
            .limit(1)
        )
    if gate is None:
        return PromotionCheck(
            True, "no_test_sets", "這個流程還沒有測試集，上線前無法確認有沒有退步。"
        )
    comparison = await session.scalar(
        select(Comparison)
        .where(
            Comparison.flow_id == flow.id,
            Comparison.test_set_id == gate.id,
            Comparison.version_a == live.number,
            Comparison.version_b == candidate.number,
            Comparison.status == "done",
        )
        .order_by(Comparison.finished_at.desc().nulls_last(), Comparison.created_at.desc())
        .limit(1)
    )
    if comparison is None or not comparison.summary:
        return PromotionCheck(
            False,
            "needs_comparison",
            f"請先在測試集「{gate.name}」上比較上線版 v{live.number} 與 v{candidate.number}，"
            "確認沒有退步後再上線。",
            test_set_id=gate.id,
        )
    summary = comparison.summary
    baseline, candidate_stats = summary["a"], summary["b"]
    found = dict(comparison_id=comparison.id, test_set_id=gate.id)
    if (
        "unscorable" not in baseline or "unscorable" not in candidate_stats
        or "execution_failed_without_expected" not in candidate_stats
        or "execution_errors" not in baseline or "execution_errors" not in candidate_stats
    ):
        return PromotionCheck(
            False, "incomplete",
            "這份比較缺少評分狀態，請用目前上線版重新比較後再上線。",
            **found,
        )
    if candidate_stats["execution_failed_without_expected"]:
        return PromotionCheck(
            False, "incomplete",
            f"v{candidate.number} 有案例執行失敗且缺少預期答案，"
            "請檢查執行錯誤、補上預期答案後重新比較。",
            **found,
        )
    errors = baseline["execution_errors"] + candidate_stats["execution_errors"]
    if errors:
        return PromotionCheck(
            False, "incomplete",
            f"比較中有 {errors} 次執行失敗，結果不能代表版本的表現。"
            "請檢查執行錯誤（例如 Ollama 是否連得上）後重新比較。",
            **found,
        )
    if baseline["unscorable"] or candidate_stats["unscorable"]:
        return PromotionCheck(
            False, "incomplete",
            "比較中有案例無法評分，請確認每筆案例的預期答案、Redis 原文暫存與 "
            "Ollama 評審模型後重新比較。",
            **found,
        )
    a, b = baseline["accuracy"], candidate_stats["accuracy"]
    if b < a:
        return PromotionCheck(
            False,
            "regression",
            f"v{candidate.number} 在「{gate.name}」上的正確率 {b:.0%}，"
            f"低於上線版 v{live.number} 的 {a:.0%}。請修正後重新比較，或附理由強制上線。",
            **found,
        )
    if summary["regressions"] > 0:
        return PromotionCheck(
            False,
            "regression",
            f"v{candidate.number} 有 {summary['regressions']} 筆案例由通過變成不通過。"
            "請修正後重新比較，或附理由強制上線。",
            **found,
        )
    return PromotionCheck(
        True,
        "ok",
        f"v{candidate.number} 在「{gate.name}」上的正確率 {b:.0%}，不低於上線版 v{live.number} 的 "
        f"{a:.0%}，沒有退步案例。",
        **found,
    )


async def set_live(
    session: AsyncSession,
    flow: Flow,
    version: FlowVersion,
    *,
    check: PromotionCheck | None = None,
    reason: str | None = None,
    actor: str = "console",
) -> VersionPromotion:
    """設為上線版的唯一入口：更新流程、寫上線紀錄與審計紀錄。"""
    forced = check is not None and not check.allowed
    comparison_id = check.comparison_id if check is not None else None
    flow.live_version_id = version.id
    if check is not None and check.test_set_id is not None and comparison_id is not None:
        flow.gate_test_set_id = check.test_set_id
    promotion = VersionPromotion(
        flow_id=flow.id,
        version_id=version.id,
        forced=forced,
        reason=mask_pii(reason) if forced and reason else None,
        comparison_id=comparison_id,
    )
    session.add(promotion)
    if check is not None:  # 新流程的第 1 版自動上線，不記審計
        note = f"（強制上線，理由：{reason}）" if forced else ""
        await record_audit(
            session,
            "version_promoted",
            summary=f"「{flow.name}」第 {version.number} 版設為上線版{note}。",
            flow_id=flow.id,
            actor=actor,
            detail={
                "version": version.number,
                "forced": forced,
                "reason": reason if forced else None,
                "check": check.code,
                "comparison_id": str(comparison_id) if comparison_id else None,
            },
        )
    await session.flush()
    return promotion


async def latest_promotions(
    session: AsyncSession, flow_id: uuid.UUID
) -> dict[uuid.UUID, VersionPromotion]:
    """每個版本最近一次的上線紀錄。"""
    newest = (
        select(VersionPromotion.version_id, func.max(VersionPromotion.created_at).label("at"))
        .where(VersionPromotion.flow_id == flow_id)
        .group_by(VersionPromotion.version_id)
        .subquery()
    )
    rows = await session.scalars(
        select(VersionPromotion).join(
            newest,
            (newest.c.version_id == VersionPromotion.version_id)
            & (newest.c.at == VersionPromotion.created_at),
        )
    )
    return {p.version_id: p for p in rows}
