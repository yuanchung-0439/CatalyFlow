import csv
import hashlib
import io
import json
import shutil
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from catalyflow.config import get_settings
from catalyflow.db.models import TestCase, TestSet
from catalyflow.safety.pii import mask_pii

MAX_CASES = 500
EMPTY_CASES = "測試集沒有任何案例，請確認 CSV 有標題列 input,expected。"
CSV_FORMAT = "CSV 格式不正確，請使用標題列 input,expected 並確認每筆案例有兩欄。"
JSON_FORMAT = "JSON 格式不正確，請上傳案例陣列，每筆案例須包含 input，可填寫 expected。"


class TestSetError(ValueError):
    pass


@dataclass(frozen=True)
class CaseInput:
    input: str
    expected: str | None


def csv_rows(content: str) -> Iterator[tuple[str, str]]:
    rows = csv.reader(io.StringIO(content, newline=""), strict=True)
    try:
        header = next(rows, None)
        if header is None:
            return
        if header != ["input", "expected"]:
            raise TestSetError(CSV_FORMAT)
        for row in rows:
            if not row:
                continue
            if len(row) != 2:
                raise TestSetError(CSV_FORMAT)
            yield row[0], row[1]
    except csv.Error as exc:
        raise TestSetError(CSV_FORMAT) from exc


def json_rows(content: str) -> Iterator[tuple[object, object]]:
    try:
        rows = json.loads(content)
    except (ValueError, RecursionError) as exc:
        raise TestSetError(JSON_FORMAT) from exc
    if not isinstance(rows, list):
        raise TestSetError(JSON_FORMAT)
    for row in rows:
        if not isinstance(row, dict):
            raise TestSetError(JSON_FORMAT)
        yield row.get("input"), row.get("expected")


def parse_cases(filename: str, data: bytes) -> list[CaseInput]:
    suffix = Path(filename).suffix.lower()
    if suffix not in {".csv", ".json"}:
        raise TestSetError("測試集格式不支援，請上傳 .csv 或 .json 檔案。")
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise TestSetError("測試集無法讀取，請以 UTF-8 編碼重新儲存後上傳。") from exc

    cases = []
    rows = csv_rows(content) if suffix == ".csv" else json_rows(content)
    for position, (value, expected) in enumerate(rows, start=1):
        if position > MAX_CASES:
            raise TestSetError(f"測試集超過 {MAX_CASES} 筆，請拆成多份後重新上傳。")
        if not isinstance(value, str) or not value.strip():
            raise TestSetError(f"第 {position} 筆案例缺少有效輸入，請在 input 欄填入文字或檔名。")
        if expected is not None and not isinstance(expected, str):
            raise TestSetError(f"第 {position} 筆案例的 expected 欄須為文字，請修改或留空。")
        try:
            for field in (value, expected or ""):
                field.encode("utf-8")
                if "\x00" in field:
                    raise ValueError
        except ValueError as exc:
            raise TestSetError(f"第 {position} 筆案例含有無效字元，請修正後重新上傳。") from exc
        cases.append(CaseInput(value, expected if expected and expected.strip() else None))
    if not cases:
        raise TestSetError(EMPTY_CASES)
    return cases


def test_set_directory(test_set_id: uuid.UUID) -> Path:
    return get_settings().data_dir.resolve() / "testsets" / str(test_set_id)


def case_file_path(test_set_id: uuid.UUID, filename: str) -> Path:
    # 執行紀錄會保存檔案路徑，使用由檔名推導的雜湊值避免存入原始檔名。
    key = hashlib.sha256(filename.encode()).hexdigest()
    suffix = Path(filename).suffix.lower()
    return test_set_directory(test_set_id) / (key + (".jpeg" if suffix == ".jpg" else suffix))


def save_case_files(test_set_id: uuid.UUID, files: Mapping[str, BinaryIO]) -> None:
    if not files:
        return
    test_set_directory(test_set_id).mkdir(parents=True, exist_ok=False)
    for filename, source in files.items():
        with case_file_path(test_set_id, filename).open("wb") as target:
            shutil.copyfileobj(source, target)


def create_test_set(session: AsyncSession, flow_id: uuid.UUID, name: str, kind: str) -> TestSet:
    test_set = TestSet(id=uuid.uuid4(), flow_id=flow_id, name=mask_pii(name), input_kind=kind)
    session.add(test_set)
    return test_set


def store_cases(session: AsyncSession, test_set: TestSet, cases: list[CaseInput]) -> None:
    is_file = test_set.input_kind == "file"
    session.add_all([
        TestCase(
            test_set_id=test_set.id,
            position=position,
            input_text=None if is_file else case.input,
            input_file=case.input if is_file else None,
            expected=case.expected,
        )
        for position, case in enumerate(cases, start=1)
    ])


async def load_cases(session: AsyncSession, test_set_id: uuid.UUID) -> list[TestCase]:
    return list(await session.scalars(
        select(TestCase).where(TestCase.test_set_id == test_set_id).order_by(TestCase.position)
    ))


async def delete_test_set(session: AsyncSession, test_set: TestSet) -> None:
    await session.delete(test_set)
