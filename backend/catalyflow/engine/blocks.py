"""各積木的執行器：收到一段文字，回傳「輸出埠 → 文字」。"""

import asyncio
import re
from typing import TYPE_CHECKING

from catalyflow.engine.agent import run_agent
from catalyflow.engine.constants import JUDGE_MODEL, JUDGE_TEMPLATE, JUDGE_YES, KNOWLEDGE_TEMPLATE
from catalyflow.flowspec.model import Block, BlockType

if TYPE_CHECKING:
    from catalyflow.engine.plan import PlannedSegment
    from catalyflow.engine.run import OnEvent


async def _condition(block: Block, text: str, seg: "PlannedSegment") -> bool:
    mode = block.settings.get("mode")
    value = str(block.settings.get("value", ""))
    if mode == "contains":
        return value.strip().lower() in text.lower()
    if mode == "equals":
        return value.strip().lower() == text.strip().lower()
    if mode == "regex":
        return re.search(value, text, re.IGNORECASE | re.DOTALL) is not None
    if mode == "llm_judge":
        prompt = JUDGE_TEMPLATE.format(condition=value, text=text)
        reply = await seg.ctx.chat(
            JUDGE_MODEL, [{"role": "user", "content": prompt}], temperature=0.0
        )
        return re.match(JUDGE_YES, reply.content) is not None
    raise ValueError(f"不支援的條件方式：{mode}")


async def execute_block(
    block: Block, text: str, seg: "PlannedSegment", on_event: "OnEvent"
) -> dict[str, str]:
    match block.type:
        case BlockType.INPUT | BlockType.SCHEDULE | BlockType.OUTPUT:
            return {"out": text}
        case BlockType.DOC_PARSE:
            ocr = bool(block.settings.get("ocr"))
            return {"out": await asyncio.to_thread(seg.ctx.parse, text, ocr)}
        case BlockType.KNOWLEDGE:
            kb_id = str(block.settings.get("knowledge_base_id", ""))
            top_k = int(block.settings.get("top_k", 4))
            found = await seg.ctx.search(kb_id, text, top_k)
            return {"out": KNOWLEDGE_TEMPLATE.format(context="\n---\n".join(found), question=text)}
        case BlockType.CONDITION:
            return {"true" if await _condition(block, text, seg) else "false": text}
        case BlockType.AGENT:
            return {"out": await run_agent(block, text, seg, on_event)}
    raise ValueError(f"{block.type} 積木不在段落中執行")
