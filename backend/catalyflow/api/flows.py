import hashlib
import io
import json
import secrets
import uuid
import zipfile
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.compiler.compile import CompileError, compile_flow, flow_stats
from catalyflow.db.models import Flow, FlowVersion, Run, utcnow
from catalyflow.db.queries import (
    compile_context,
    get_active_flow,
    get_version,
    knowledge_base_collections,
    latest_version_number,
    new_flow_version,
)
from catalyflow.db.session import get_session
from catalyflow.flowspec.model import BlockType, FlowSpec, ValidationIssue
from catalyflow.flowspec.schedule import editable_spec
from catalyflow.flowspec.validate import block_label, validate_flow
from catalyflow.promotion import PromotionCheck, latest_promotions, promotion_check, set_live

router = APIRouter(prefix="/flows", tags=["flows"])
Session = Annotated[AsyncSession, Depends(get_session)]


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

SEGMENT_README = """這個流程被切成 {count} 個 Langflow 流程檔，請從 segment-1.json 開始執行。
CatalyFlow 會在「文件解析」之後，以及「人工審核」「安全檢查」前後切段：段與段之間由 CatalyFlow
檢查內容或等人核准。在 Langflow 中使用時，請把前一段的輸出當作下一段的輸入："""
ENTRY_README = {
    BlockType.DOC_PARSE: (
        "接在「{label}」（文件解析）之後，CatalyFlow 會先檢查解析出的文字有沒有提示注入"
    ),
    BlockType.APPROVAL: "接在「{label}」（人工審核）之後，審核者核准後才繼續",
    BlockType.SAFETY: "接在「{label}」（安全檢查）之後，通過檢查才繼續",
}
KNOWLEDGE_README = (
    "匯入 Langflow 後，請在每個知識庫積木對應的 PGVector 節點中自行填入 PostgreSQL 連線字串。"
)


class FlowCreate(BaseModel):
    name: str
    spec: dict[str, Any]


class FlowUpdate(BaseModel):
    name: str | None = None
    spec: dict[str, Any]
    base_version: int | None = None


class FlowRename(BaseModel):
    name: str


class ValidateRequest(BaseModel):
    spec: dict[str, Any] | None = None


class FlowSummary(BaseModel):
    id: uuid.UUID
    name: str
    version: int
    created_at: datetime
    updated_at: datetime
    live_version: int | None = None


class LastRun(BaseModel):
    status: str
    created_at: datetime


class FlowListItem(FlowSummary):
    block_types: list[str]
    last_run: LastRun | None


class FlowDetail(FlowSummary):
    spec: dict[str, Any]


class PromotionInfo(BaseModel):
    created_at: datetime
    forced: bool
    reason: str | None


class VersionInfo(BaseModel):
    id: uuid.UUID
    number: int
    created_at: datetime
    live: bool = False
    promotion: PromotionInfo | None = None


class PromoteIn(BaseModel):
    force_reason: str | None = Field(default=None, max_length=2000)


class IssuesError(Exception):
    def __init__(self, issues: list[ValidationIssue]):
        self.issues = issues


def issues_response(issues: list[ValidationIssue]) -> JSONResponse:
    return JSONResponse(status_code=422, content={"issues": [i.model_dump() for i in issues]})


def parse_spec(raw: dict[str, Any]) -> tuple[FlowSpec | None, list[ValidationIssue]]:
    try:
        return FlowSpec.model_validate(raw), []
    except ValidationError as exc:
        where = ".".join(str(p) for p in exc.errors()[0]["loc"])
        message = f"流程格式不正確（{where}），請重新整理畫布後再儲存。"
        return None, [ValidationIssue(block_id=None, code="invalid_format", message=message)]


async def checked_spec(session: AsyncSession, raw: dict[str, Any]) -> FlowSpec:
    spec, issues = parse_spec(raw)
    if spec is not None:
        known = set(await knowledge_base_collections(session))
        issues = validate_flow(spec, known_knowledge_bases=known)
    if issues or spec is None:
        raise IssuesError(issues)
    return spec


def prepare_version(flow_id: uuid.UUID, number: int, spec: FlowSpec) -> FlowVersion:
    try:
        return new_flow_version(flow_id, number, spec)
    except OSError as exc:
        raise HTTPException(503, "無法儲存排程文字，請確認資料目錄可寫入後再儲存。") from exc


async def require_flow(
    session: AsyncSession, flow_id: uuid.UUID, *, for_update: bool = False
) -> Flow:
    flow = await get_active_flow(session, flow_id, for_update=for_update)
    if flow is None:
        raise HTTPException(404, "找不到這個流程，它可能已被封存。請回到流程列表重新選擇。")
    return flow


async def require_version(
    session: AsyncSession, flow_id: uuid.UUID, number: int | None
) -> FlowVersion:
    version = await get_version(session, flow_id, number)
    if version is None:
        raise HTTPException(404, f"找不到這個流程的第 {number} 版。")
    return version


@router.post("", status_code=201)
async def create_flow(body: FlowCreate, session: Session) -> dict[str, Any]:
    spec = await checked_spec(session, body.spec)
    flow = Flow(name=body.name.strip() or "未命名流程")
    session.add(flow)
    await session.flush()
    first = prepare_version(flow.id, 1, spec)
    session.add(first)
    await session.flush()
    await set_live(session, flow, first)
    await session.commit()
    return {"id": str(flow.id), "name": flow.name, "version": 1}


@router.get("")
async def list_flows(session: Session) -> list[FlowListItem]:
    latest = (
        select(FlowVersion.flow_id, func.max(FlowVersion.number).label("number"))
        .group_by(FlowVersion.flow_id)
        .subquery()
    )
    rows = await session.execute(
        select(Flow, FlowVersion.number, FlowVersion.spec)
        .join(latest, latest.c.flow_id == Flow.id)
        .join(
            FlowVersion,
            (FlowVersion.flow_id == Flow.id) & (FlowVersion.number == latest.c.number),
        )
        .where(Flow.archived.is_(False))
        .order_by(Flow.updated_at.desc())
    )
    last_runs = await session.execute(
        select(FlowVersion.flow_id, Run.status, Run.created_at)
        .join(FlowVersion, Run.flow_version_id == FlowVersion.id)
        .distinct(FlowVersion.flow_id)
        .order_by(FlowVersion.flow_id, Run.created_at.desc())
    )
    last = {
        flow_id: LastRun(status=status, created_at=created_at)
        for flow_id, status, created_at in last_runs.all()
    }
    live_numbers = dict(
        (
            await session.execute(
                select(Flow.id, FlowVersion.number).join(
                    FlowVersion, FlowVersion.id == Flow.live_version_id
                )
            )
        ).all()
    )
    return [
        FlowListItem(
            id=flow.id,
            name=flow.name,
            version=number,
            created_at=flow.created_at,
            updated_at=flow.updated_at,
            block_types=[b["type"] for b in spec["blocks"]],
            last_run=last.get(flow.id),
            live_version=live_numbers.get(flow.id),
        )
        for flow, number, spec in rows.all()
    ]


@router.get("/{flow_id}/stats")
async def get_flow_stats(
    flow_id: uuid.UUID, session: Session, version: int | None = None
) -> dict[str, int]:
    await require_flow(session, flow_id)
    found = await require_version(session, flow_id, version)
    spec, issues = parse_spec(found.spec)
    if spec is None:
        raise IssuesError(issues)
    ctx = await compile_context(session, for_export=True)
    try:
        compiled = compile_flow(spec, ctx)
    except CompileError as exc:
        raise IssuesError(exc.issues) from exc
    return flow_stats(spec, compiled)


@router.get("/{flow_id}")
async def get_flow(flow_id: uuid.UUID, session: Session, version: int | None = None) -> FlowDetail:
    flow = await require_flow(session, flow_id)
    found = await require_version(session, flow_id, version)
    try:
        spec = editable_spec(found.id, found.spec)
    except OSError as exc:
        raise HTTPException(503, "無法讀取這個版本的排程文字，請確認共用資料目錄。") from exc
    return FlowDetail(
        id=flow.id,
        name=flow.name,
        version=found.number,
        created_at=flow.created_at,
        updated_at=flow.updated_at,
        spec=spec,
        live_version=await live_number(session, flow),
    )


@router.put("/{flow_id}")
async def update_flow(flow_id: uuid.UUID, body: FlowUpdate, session: Session) -> dict[str, int]:
    flow = await require_flow(session, flow_id, for_update=True)
    latest = await latest_version_number(session, flow_id)
    if body.base_version is not None and body.base_version != latest:
        raise HTTPException(
            409, f"這個流程已在別處更新為第 {latest} 版。請重新整理頁面，確認內容後再儲存。"
        )
    spec = await checked_spec(session, body.spec)
    number = latest + 1
    session.add(prepare_version(flow.id, number, spec))
    if body.name and body.name.strip():
        flow.name = body.name.strip()
    flow.updated_at = utcnow()
    await session.commit()
    return {"version": number}


@router.patch("/{flow_id}")
async def rename_flow(
    flow_id: uuid.UUID, body: FlowRename, session: Session
) -> dict[str, str | int]:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "請輸入流程名稱。")
    flow = await require_flow(session, flow_id, for_update=True)
    version = await latest_version_number(session, flow_id)
    flow.name = name
    flow.updated_at = utcnow()
    await session.commit()
    return {"id": str(flow.id), "name": flow.name, "version": version}


@router.get("/{flow_id}/versions")
async def list_versions(flow_id: uuid.UUID, session: Session) -> list[VersionInfo]:
    flow = await require_flow(session, flow_id)
    rows = await session.scalars(
        select(FlowVersion)
        .where(FlowVersion.flow_id == flow_id)
        .order_by(FlowVersion.number.desc())
    )
    promotions = await latest_promotions(session, flow_id)
    infos = []
    for v in rows:
        promotion = promotions.get(v.id)
        infos.append(
            VersionInfo(
                id=v.id,
                number=v.number,
                created_at=v.created_at,
                live=v.id == flow.live_version_id,
                promotion=PromotionInfo(
                    created_at=promotion.created_at,
                    forced=promotion.forced,
                    reason=promotion.reason,
                )
                if promotion
                else None,
            )
        )
    return infos


async def live_number(session: AsyncSession, flow: Flow) -> int | None:
    if flow.live_version_id is None:
        return None
    return await session.scalar(
        select(FlowVersion.number).where(FlowVersion.id == flow.live_version_id)
    )


@router.get("/{flow_id}/versions/{number}/promotion-check")
async def get_promotion_check(flow_id: uuid.UUID, number: int, session: Session) -> PromotionCheck:
    flow = await require_flow(session, flow_id)
    candidate = await require_version(session, flow_id, number)
    return await promotion_check(session, flow, candidate)


@router.post("/{flow_id}/versions/{number}/promote")
async def promote_version(
    flow_id: uuid.UUID, number: int, body: PromoteIn, session: Session
) -> dict[str, Any]:
    flow = await require_flow(session, flow_id, for_update=True)
    candidate = await require_version(session, flow_id, number)
    if flow.live_version_id == candidate.id:
        raise HTTPException(400, f"第 {number} 版已經是上線版。")
    check = await promotion_check(session, flow, candidate)
    reason = (body.force_reason or "").strip()
    if not check.allowed and (check.code != "regression" or not reason):
        raise HTTPException(409, asdict(check) | {"comparison_id": _str(check.comparison_id),
                                                   "test_set_id": _str(check.test_set_id)})
    await set_live(session, flow, candidate, check=check, reason=reason or None)
    await session.commit()
    return {"live_version": number, "forced": not check.allowed, "check": check}


def _str(value: uuid.UUID | None) -> str | None:
    return None if value is None else str(value)


@router.post("/{flow_id}/webhook")
async def create_webhook(flow_id: uuid.UUID, session: Session) -> dict[str, str]:
    """產生或更換 Webhook token；token 只在這次回應中出現，資料庫只存雜湊值。"""
    flow = await require_flow(session, flow_id, for_update=True)
    token = secrets.token_urlsafe(32)
    flow.webhook_token = token_hash(token)
    await session.commit()
    return {"token": token, "url": f"/api/hooks/{token}"}


@router.delete("/{flow_id}/webhook", status_code=204)
async def delete_webhook(flow_id: uuid.UUID, session: Session) -> Response:
    flow = await require_flow(session, flow_id, for_update=True)
    flow.webhook_token = None
    await session.commit()
    return Response(status_code=204)


@router.post("/{flow_id}/validate")
async def validate(
    flow_id: uuid.UUID, session: Session, body: ValidateRequest | None = None
) -> dict[str, list[ValidationIssue]]:
    await require_flow(session, flow_id)
    raw = body.spec if body and body.spec is not None else None
    if raw is None:
        raw = (await require_version(session, flow_id, None)).spec
    spec, issues = parse_spec(raw)
    if spec is not None:
        known = set(await knowledge_base_collections(session))
        issues = validate_flow(spec, known_knowledge_bases=known)
    return {"issues": issues}


@router.get("/{flow_id}/export")
async def export_flow(flow_id: uuid.UUID, session: Session, version: int | None = None) -> Response:
    flow = await require_flow(session, flow_id)
    found = await require_version(session, flow_id, version)
    spec = FlowSpec.model_validate(found.spec)
    compiled = compile_flow(spec, await compile_context(session, for_export=True))
    segments = [segment for segment in compiled.segments if segment.flow is not None]
    count = len(segments)
    has_knowledge = any(block.type == BlockType.KNOWLEDGE for block in spec.blocks)
    stem = f"catalyflow-{flow.id.hex[:8]}-v{found.number}"
    if count == 1 and not has_knowledge:
        content = json.dumps(segments[0].flow, ensure_ascii=False, indent=2)
        return Response(
            content=content.encode(),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{stem}.json"'},
        )
    readme = ["CatalyFlow 匯出說明"]
    if count > 1:
        blocks = {block.id: block for block in spec.blocks}
        lines = [SEGMENT_README.format(count=count)]
        for number, segment in enumerate(segments, start=1):
            entry = blocks.get(segment.entry_block or "")
            note = "從流程的起點開始"
            if entry is not None:
                note = ENTRY_README[entry.type].format(label=block_label(entry))
            lines.append(f"- segment-{number}.json：{note}。")
        readme.append("\n".join(lines))
    if has_knowledge:
        readme.append(KNOWLEDGE_README)
    readme.append(f"由 CatalyFlow 編譯，對應 Langflow {compiled.langflow_version}。")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for number, segment in enumerate(segments, start=1):
            archive.writestr(
                f"segment-{number}.json",
                json.dumps(segment.flow, ensure_ascii=False, indent=2),
            )
        archive.writestr("README.txt", "\n\n".join(readme) + "\n")
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{stem}.zip"'},
    )


@router.delete("/{flow_id}", status_code=204)
async def archive_flow(flow_id: uuid.UUID, session: Session) -> Response:
    flow = await require_flow(session, flow_id)
    flow.archived = True
    flow.updated_at = utcnow()
    await session.commit()
    return Response(status_code=204)
