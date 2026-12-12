from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class BlockType(StrEnum):
    INPUT = "input"
    DOC_PARSE = "doc_parse"
    AGENT = "agent"
    TOOL = "tool"
    KNOWLEDGE = "knowledge"
    CONDITION = "condition"
    APPROVAL = "approval"
    SAFETY = "safety"
    SCHEDULE = "schedule"
    OUTPUT = "output"


class PortType(StrEnum):
    TEXT = "text"
    DOCUMENT = "document"
    DATA = "data"


class Block(BaseModel):
    id: str
    type: BlockType
    settings: dict[str, Any] = Field(default_factory=dict)
    position: dict[str, float] = Field(default_factory=lambda: {"x": 0.0, "y": 0.0})


class Link(BaseModel):
    source: str
    source_port: str
    target: str
    target_port: str


class FlowSpec(BaseModel):
    format_version: Literal[1] = 1
    blocks: list[Block]
    links: list[Link]


class ValidationIssue(BaseModel):
    block_id: str | None
    code: str
    message: str
