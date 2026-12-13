"""排程文字若含個資，版本紀錄只保留遮罩後的顯示文字。"""

import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

from catalyflow.config import get_settings
from catalyflow.flowspec.model import Block, BlockType, FlowSpec
from catalyflow.safety.pii import mask_pii

ORIGINAL_TEXT = "text_has_original"


def schedule_block(spec: FlowSpec) -> Block | None:
    return next((block for block in spec.blocks if block.type == BlockType.SCHEDULE), None)


def original_path(version_id: uuid.UUID) -> Path:
    return get_settings().data_dir / "schedule-inputs" / f"{version_id}.txt"


def protect_schedule_text(version_id: uuid.UUID, spec: dict[str, Any]) -> bool:
    """原文跟著不可變的版本保存於共用資料目錄，供編輯器及排程取得。"""
    for block in spec.get("blocks", []):
        if block["type"] != BlockType.SCHEDULE:
            continue
        settings = block["settings"]
        text = settings.get("text")
        if not isinstance(text, str) or (masked := mask_pii(text)) == text:
            return False
        target = original_path(version_id)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        file = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=target.parent, delete=False
        )
        temporary = Path(file.name)
        try:
            with file:
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        settings[ORIGINAL_TEXT] = True
        settings["text"] = masked
        return True
    return False


def schedule_text(version_id: uuid.UUID, block: Block) -> str:
    if block.settings.get(ORIGINAL_TEXT):
        return original_path(version_id).read_bytes().decode("utf-8")
    return str(block.settings["text"])


def editable_spec(version_id: uuid.UUID, spec: dict[str, Any]) -> dict[str, Any]:
    editable = FlowSpec.model_validate(spec)
    block = schedule_block(editable)
    if block is None or not block.settings.get(ORIGINAL_TEXT):
        return spec
    block.settings["text"] = schedule_text(version_id, block)
    block.settings.pop(ORIGINAL_TEXT)
    return editable.model_dump(mode="json")
