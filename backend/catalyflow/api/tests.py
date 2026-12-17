import asyncio
import logging
import shutil
import uuid
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Annotated, Any, BinaryIO

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from catalyflow.api.flows import Session, require_flow, require_version
from catalyflow.api.runs import Queue, check_upload, start_kind
from catalyflow.config import get_settings
from catalyflow.db.models import Comparison, TestCase, TestSet
from catalyflow.flowspec.model import BlockType, FlowSpec
from catalyflow.safety.pii import mask_pii
from catalyflow.testing import compare, testsets
from catalyflow.testing.scoring import ScoreMode

logger = logging.getLogger(__name__)


class TestingRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def localized_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                location = exc.errors()[0]["loc"]
                if location[0] == "path":
                    message = "識別碼格式不正確，請回到列表重新選擇。"
                elif "scoring" in location:
                    message = (
                        "評分設定格式不正確，請選擇 exact、contains 或 judge，模型名稱須為文字。"
                    )
                else:
                    message = "比較資料格式不正確，請選擇測試集及兩個版本，再確認輸出積木。"
                raise HTTPException(422, message) from exc

        return localized_handler


router = APIRouter(tags=["testing"], route_class=TestingRoute)


class TestSetOut(BaseModel):
    id: uuid.UUID
    flow_id: uuid.UUID
    name: str
    input_kind: str
    created_at: datetime


class TestCaseOut(BaseModel):
    id: uuid.UUID
    position: int
    input_text: str | None
    input_file: str | None
    expected: str | None


class TestSetDetail(TestSetOut):
    cases: list[TestCaseOut]


async def require_test_set(
    session: AsyncSession, test_set_id: uuid.UUID, *, for_update: bool = False,
) -> TestSet:
    result = await session.get(TestSet, test_set_id, with_for_update=for_update)
    if result is None:
        raise HTTPException(404, "找不到這份測試集，請回到測試集列表重新選擇。")
    return result


def validate_files(
    kind: str, cases: list[testsets.CaseInput], uploads: list[UploadFile],
) -> dict[str, BinaryIO]:
    if kind == "text":
        if uploads:
            raise HTTPException(400, "這個流程使用文字輸入，請移除附件並在 input 欄填入文字。")
        return {}

    files: dict[str, BinaryIO] = {}
    for upload in uploads:
        try:
            check_upload(upload, upload.size or 0)
        except HTTPException as exc:
            raise HTTPException(exc.status_code, mask_pii(exc.detail)) from exc
        filename = upload.filename or ""
        if filename in files:
            name = mask_pii(filename)
            raise HTTPException(400, f"附件「{name}」重複，請為每個不同檔案使用不同名稱。")
        files[filename] = upload.file
    required = list(dict.fromkeys(case.input for case in cases))
    missing = [name for name in required if name not in files]
    if missing:
        names = mask_pii("、".join(f"「{name}」" for name in missing))
        raise HTTPException(400, f"缺少附件 {names}。請一併上傳這些檔案，檔名須與 input 欄相同。")
    return {name: files[name] for name in required}


@router.post("/flows/{flow_id}/test-sets", response_model=TestSetOut, status_code=201)
async def upload_test_set(flow_id: uuid.UUID, request: Request, session: Session) -> TestSet:
    await require_flow(session, flow_id)
    version = await require_version(session, flow_id, None)
    kind = start_kind(FlowSpec.model_validate(version.spec))
    try:
        form = await request.form(max_files=testsets.MAX_CASES + 1)
    except StarletteHTTPException as exc:
        raise HTTPException(400, "無法讀取上傳表單，請確認案例檔案與附件數量後重新上傳。") from exc

    try:
        name = form.get("name")
        if not isinstance(name, str) or not name.strip() or "\x00" in name:
            raise HTTPException(400, "請在 name 欄填入有效的測試集名稱。")
        cases_upload = form.get("cases")
        if not isinstance(cases_upload, UploadFile) or not cases_upload.filename:
            raise HTTPException(400, "請在 cases 欄上傳 .csv 或 .json 案例檔案。")
        limit = get_settings().max_upload_mb
        if (cases_upload.size or 0) > limit * 1024 * 1024:
            raise HTTPException(400, f"案例檔案超過 {limit} MB，請拆成多份後重新上傳。")
        try:
            cases = testsets.parse_cases(cases_upload.filename, await cases_upload.read())
        except testsets.TestSetError as exc:
            raise HTTPException(400, str(exc)) from exc
        uploads = [value for value in form.getlist("files") if isinstance(value, UploadFile)]
        files = validate_files(kind, cases, uploads)

        test_set = testsets.create_test_set(session, flow_id, name.strip(), kind)
        try:
            await session.flush()
            names = testsets.store_cases(session, test_set, cases)
            attachments = {names[name]: source for name, source in files.items()}
            await asyncio.to_thread(testsets.save_originals, test_set.id, cases, attachments)
            await session.commit()
        except Exception as exc:
            await asyncio.to_thread(shutil.rmtree, testsets.test_set_directory(test_set.id), True)
            logger.exception("無法儲存測試集 %s", test_set.id)
            raise HTTPException(503, "無法儲存測試集，請確認資料庫與檔案儲存空間後重試。") from exc
        return test_set
    finally:
        await form.close()


@router.get("/flows/{flow_id}/test-sets", response_model=list[TestSetOut])
async def list_test_sets(flow_id: uuid.UUID, session: Session) -> list[TestSet]:
    await require_flow(session, flow_id)
    return list(await session.scalars(
        select(TestSet).where(TestSet.flow_id == flow_id).order_by(TestSet.created_at.desc())
    ))


@router.get("/test-sets/{test_set_id}", response_model=TestSetDetail)
async def get_test_set(test_set_id: uuid.UUID, session: Session) -> TestSetDetail:
    test_set = await require_test_set(session, test_set_id)
    cases = await testsets.load_cases(session, test_set_id)
    return TestSetDetail(
        **TestSetOut.model_validate(test_set, from_attributes=True).model_dump(),
        cases=[TestCaseOut.model_validate(case, from_attributes=True) for case in cases],
    )


@router.delete("/test-sets/{test_set_id}", status_code=204)
async def delete_test_set(test_set_id: uuid.UUID, session: Session) -> None:
    test_set = await require_test_set(session, test_set_id, for_update=True)
    in_use = await session.scalar(
        select(Comparison.id).where(Comparison.test_set_id == test_set_id).limit(1)
    )
    if in_use is not None:
        raise HTTPException(409, "已有版本比較使用這份測試集。請保留此測試集，或另建一份測試集。")
    try:
        await asyncio.to_thread(shutil.rmtree, testsets.test_set_directory(test_set_id))
    except FileNotFoundError:
        pass
    except OSError as exc:
        message = "無法刪除測試集的原始檔案，請確認檔案儲存空間權限後重試。"
        raise HTTPException(503, message) from exc
    await testsets.delete_test_set(session, test_set)
    await session.commit()


class ScoringRequest(BaseModel):
    mode: ScoreMode
    judge_model: str | None = None

    @field_validator("judge_model")
    @classmethod
    def check_model_name(cls, name: str | None) -> str | None:
        if name is not None and (not name.strip() or "\x00" in name):
            raise ValueError("請填入有效的 Ollama 模型名稱，或省略模型名稱以使用預設模型。")
        return name.strip() if name else None


class ComparisonRequest(BaseModel):
    test_set_id: uuid.UUID
    version_a: Annotated[int, Field(gt=0, strict=True)]
    version_b: Annotated[int, Field(gt=0, strict=True)]
    output_block_id: str | None = None
    scoring: ScoringRequest


class ComparisonOut(BaseModel):
    id: uuid.UUID
    flow_id: uuid.UUID
    test_set_id: uuid.UUID
    version_a: int
    version_b: int
    output_block_id: str
    scoring: dict[str, str]
    status: str
    created_at: datetime
    finished_at: datetime | None
    summary: dict[str, Any] | None


class ComparisonSide(BaseModel):
    run_id: uuid.UUID
    status: str
    assessment: compare.Assessment
    output: str | None
    passed: bool | None
    elapsed_ms: int | None


class ComparisonRow(BaseModel):
    case: TestCaseOut
    a: ComparisonSide
    b: ComparisonSide
    regression: bool


class ComparisonDetail(ComparisonOut):
    items: list[ComparisonRow]
    progress: dict[str, int]


def choose_output(spec_a: FlowSpec, spec_b: FlowSpec, selected: str | None) -> str:
    outputs_a = [block.id for block in spec_a.blocks if block.type == BlockType.OUTPUT]
    outputs_b = {block.id for block in spec_b.blocks if block.type == BlockType.OUTPUT}
    output_id = next(iter(outputs_a), None) if selected is None else selected
    if output_id is None or output_id not in outputs_a or output_id not in outputs_b:
        raise HTTPException(400, "選定的輸出積木在兩個版本中找不到，請選擇兩版都有的輸出積木。")
    return output_id


@router.post("/flows/{flow_id}/comparisons", response_model=ComparisonOut, status_code=201)
async def create_comparison(
    flow_id: uuid.UUID, body: ComparisonRequest, session: Session, queue: Queue,
) -> Comparison:
    await require_flow(session, flow_id)
    if body.version_a == body.version_b:
        raise HTTPException(400, "兩個版本相同，請選擇不同版本再開始比較。")
    test_set = await require_test_set(session, body.test_set_id, for_update=True)
    if test_set.flow_id != flow_id:
        raise HTTPException(400, "這份測試集屬於其他流程，請選擇目前流程的測試集。")

    version_a = await require_version(session, flow_id, body.version_a)
    version_b = await require_version(session, flow_id, body.version_b)
    spec_a = FlowSpec.model_validate(version_a.spec)
    spec_b = FlowSpec.model_validate(version_b.spec)
    if any(start_kind(spec) != test_set.input_kind for spec in (spec_a, spec_b)):
        raise HTTPException(
            400, "版本與測試集的輸入類型不同，請選擇同樣使用文字或檔案的版本與測試集。"
        )
    output_id = choose_output(spec_a, spec_b, body.output_block_id)
    try:
        return await compare.create_comparison(
            session, queue, test_set, version_a, version_b, output_id,
            body.scoring.model_dump(exclude_none=True),
        )
    except compare.ComparisonUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/flows/{flow_id}/comparisons", response_model=list[ComparisonOut])
async def list_comparisons(flow_id: uuid.UUID, session: Session) -> list[Comparison]:
    await require_flow(session, flow_id)
    return list(await session.scalars(
        select(Comparison)
        .where(Comparison.flow_id == flow_id)
        .order_by(Comparison.created_at.desc())
    ))


@router.get("/comparisons/{comparison_id}", response_model=ComparisonDetail)
async def get_comparison(comparison_id: uuid.UUID, session: Session) -> ComparisonDetail:
    rows = await compare.load_items(session, comparison_id)
    if not rows:
        raise HTTPException(404, "找不到這筆版本比較，請回到比較列表重新選擇。")
    comparison = rows[0][0]
    by_case: dict[uuid.UUID, tuple[TestCase, dict[int, ComparisonSide]]] = {}
    scored = finished = 0
    for _, case, item, run, output in rows:
        if run.status not in ("queued", "running"):
            finished += 1
        _, sides = by_case.setdefault(case.id, (case, {}))
        assessment = compare.assessment(item, run.status, has_expected=case.expected is not None)
        sides[item.version] = ComparisonSide(
            run_id=run.id, status=run.status, assessment=assessment, output=output,
            passed=item.passed,
            elapsed_ms=compare.elapsed_ms(run.started_at, run.finished_at),
        )
        if assessment != "pending":
            scored += 1
    items = []
    for case, sides in by_case.values():
        a, b = sides[comparison.version_a], sides[comparison.version_b]
        items.append(ComparisonRow(case=TestCaseOut.model_validate(case, from_attributes=True),
                                   a=a, b=b, regression=compare.is_regression(a.passed, b.passed)))
    return ComparisonDetail(
        **ComparisonOut.model_validate(comparison, from_attributes=True).model_dump(),
        items=items, progress={"finished": finished, "scored": scored, "total": len(rows)},
    )
