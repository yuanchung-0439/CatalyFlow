"""Agent 積木：向 Ollama 對話，模型要求時呼叫接上的工具，直到給出最後回答。"""

import json
import time
from typing import TYPE_CHECKING, Any

from catalyflow.engine.constants import DEFAULT_TEMPERATURE
from catalyflow.engine.tools import CALCULATOR_TOOL, READ_URL_TOOL, calculate
from catalyflow.flowspec.model import Block, BlockType
from catalyflow.runner.events import CallEvent, StepEvent, StepStatus

if TYPE_CHECKING:
    from catalyflow.engine.plan import PlannedSegment
    from catalyflow.engine.run import OnEvent

TOOL_DEFINITIONS = {"calculator": CALCULATOR_TOOL, "url_reader": READ_URL_TOOL}


def attached_tools(agent: Block, seg: "PlannedSegment") -> dict[str, Block]:
    """接到這個 Agent「工具」埠的工具積木，以工具名稱為 key。"""
    blocks = {b.id: b for b in seg.spec.blocks}
    found: dict[str, Block] = {}
    for link in seg.spec.links:
        if link.target != agent.id or link.target_port != "tools":
            continue
        source = blocks[link.source]
        if source.type == BlockType.TOOL:
            definition = TOOL_DEFINITIONS[str(source.settings.get("tool_kind"))]
            found[definition["function"]["name"]] = source
    return found


def _arguments(raw: dict[str, Any] | str) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    parsed = json.loads(raw) if raw.strip() else {}
    if not isinstance(parsed, dict):
        raise ValueError("工具參數必須是物件")
    return parsed


TASK_ARGUMENT = {"calculator": "expression", "read_url": "url"}


async def _call_tool(name: str, args: dict[str, Any], seg: "PlannedSegment") -> str:
    if name == "calculator":
        return calculate(str(args.get("expression", "")))
    if name == "read_url":
        return await seg.ctx.read_url(str(args.get("url", "")))
    raise KeyError(name)


async def run_agent(block: Block, text: str, seg: "PlannedSegment", on_event: "OnEvent") -> str:
    settings = block.settings
    model = str(settings.get("model", ""))
    temperature = float(settings.get("temperature", DEFAULT_TEMPERATURE))
    messages: list[dict[str, Any]] = []
    instructions = str(settings.get("instructions", "")).strip()
    if instructions:
        messages.append({"role": "system", "content": instructions})
    messages.append({"role": "user", "content": text})
    tools = attached_tools(block, seg)
    definitions = [
        TOOL_DEFINITIONS[str(tool.settings.get("tool_kind"))] for tool in tools.values()
    ]
    used = 0
    while True:
        offer = definitions if definitions and used < seg.ctx.tool_call_limit else None
        reply = await seg.ctx.chat(model, messages, tools=offer, temperature=temperature)
        if not reply.tool_calls or offer is None:
            return reply.content
        messages.append({
            "role": "assistant",
            "content": reply.content,
            "tool_calls": [
                {"function": {"name": c.name, "arguments": c.arguments}} for c in reply.tool_calls
            ],
        })
        for call in reply.tool_calls:
            used += 1
            tool_block = tools.get(call.name)
            callee = tool_block.id if tool_block is not None else call.name
            args = _arguments(call.arguments)
            task = str(args.get(TASK_ARGUMENT.get(call.name, ""), ""))
            started = time.monotonic()
            await on_event(CallEvent(block.id, callee, used, "running", task=task))
            if tool_block is not None:
                await on_event(StepEvent(tool_block.id, StepStatus.RUNNING))
            try:
                result = await _call_tool(call.name, args, seg)
            except Exception as exc:
                await on_event(CallEvent(block.id, callee, used, "failed", error=str(exc)))
                raise
            elapsed = int((time.monotonic() - started) * 1000)
            if tool_block is not None:
                await on_event(
                    StepEvent(tool_block.id, StepStatus.DONE, output=result, elapsed_ms=elapsed)
                )
            await on_event(
                CallEvent(block.id, callee, used, "done", result=result, elapsed_ms=elapsed)
            )
            messages.append({"role": "tool", "tool_name": call.name, "content": result})
