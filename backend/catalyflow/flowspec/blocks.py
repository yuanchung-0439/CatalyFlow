from dataclasses import dataclass, field
from typing import Any

from catalyflow.flowspec.model import BlockType, PortType


@dataclass(frozen=True)
class BlockDef:
    type: BlockType
    label: str
    inputs: dict[str, PortType]
    outputs: dict[str, PortType]
    required_settings: list[str] = field(default_factory=list)


T, D, X = PortType.TEXT, PortType.DOCUMENT, PortType.DATA

BLOCKS: dict[BlockType, BlockDef] = {
    BlockType.INPUT: BlockDef(BlockType.INPUT, "輸入", {}, {"out": T}, ["kind"]),
    BlockType.DOC_PARSE: BlockDef(BlockType.DOC_PARSE, "文件解析", {"in": D}, {"out": T}),
    BlockType.AGENT: BlockDef(
        BlockType.AGENT, "Agent", {"in": T, "tools": X}, {"out": T, "as_tool": X},
        ["instructions", "model"],
    ),
    BlockType.TOOL: BlockDef(BlockType.TOOL, "工具", {}, {"out": X}, ["tool_kind"]),
    BlockType.KNOWLEDGE: BlockDef(
        BlockType.KNOWLEDGE, "知識庫", {"in": T}, {"out": T, "as_tool": X}, ["knowledge_base_id"]
    ),
    BlockType.CONDITION: BlockDef(
        BlockType.CONDITION, "條件分支", {"in": T}, {"true": T, "false": T}, ["mode", "value"]
    ),
    BlockType.APPROVAL: BlockDef(BlockType.APPROVAL, "人工審核", {"in": T}, {"out": T}),
    BlockType.SAFETY: BlockDef(BlockType.SAFETY, "安全檢查", {"in": T}, {"out": T}),
    BlockType.SCHEDULE: BlockDef(BlockType.SCHEDULE, "排程觸發", {}, {"out": T}, ["cron", "kind"]),
    BlockType.OUTPUT: BlockDef(BlockType.OUTPUT, "輸出", {"in": T}, {}),
}

START_TYPES = {BlockType.INPUT, BlockType.SCHEDULE}

SETTING_LABELS = {
    "kind": "輸入類型",
    "instructions": "指示",
    "model": "模型",
    "tool_kind": "工具種類",
    "knowledge_base_id": "知識庫",
    "mode": "條件方式",
    "value": "條件內容",
    "cron": "排程時間",
    "text": "固定輸入文字",
    "threshold": "信心門檻",
    "retries": "重試次數",
    "retry_base_seconds": "重試間隔秒數",
    "when_to_use": "什麼時候找它",
}

PORT_TYPE_LABELS = {PortType.TEXT: "文字", PortType.DOCUMENT: "文件", PortType.DATA: "工具"}


def output_port_type(block_type: BlockType, port: str, settings: dict[str, Any]) -> PortType | None:
    """輸入與排程積木的輸出型別取決於設定：kind=file 時輸出文件。"""
    if block_type in START_TYPES and port == "out":
        return PortType.DOCUMENT if settings.get("kind") == "file" else PortType.TEXT
    return BLOCKS[block_type].outputs.get(port)
