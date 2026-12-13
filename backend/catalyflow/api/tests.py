import asyncio
import logging
import shutil
import uuid
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Any, BinaryIO

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from catalyflow.api.flows import Session, require_flow, require_version
from catalyflow.api.runs import check_upload, start_kind
from catalyflow.config import get_settings
from catalyflow.db.models import TestSet
from catalyflow.flowspec.model import FlowSpec
from catalyflow.testing import testsets

logger = logging.getLogger(__name__)


class TestingRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def localized_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                raise HTTPException(422, "識別碼格式不正確，請回到列表重新選擇。") from exc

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
        check_upload(upload, upload.size or 0)
        filename = upload.filename or ""
        if filename in files:
            raise HTTPException(400, f"附件「{filename}」重複，請為每個不同檔案使用不同名稱。")
        files[filename] = upload.file
    required = list(dict.fromkeys(case.input for case in cases))
    missing = [name for name in required if name not in files]
    if missing:
        names = "、".join(f"「{name}」" for name in missing)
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
            testsets.store_cases(session, test_set, cases)
            await asyncio.to_thread(testsets.save_case_files, test_set.id, files)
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
    await testsets.delete_test_set(session, test_set)
    await session.commit()
    if test_set.input_kind == "file":
        try:
            await asyncio.to_thread(shutil.rmtree, testsets.test_set_directory(test_set_id))
        except FileNotFoundError:
            pass
        except OSError:
            logger.exception("無法刪除測試集 %s 的附件，請檢查檔案儲存空間權限。", test_set_id)
