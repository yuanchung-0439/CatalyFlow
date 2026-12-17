"""Agent 積木：向 Ollama 對話，模型要求時呼叫接上的工具、知識庫或下屬 Agent，直到給出最後回答。"""

import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from catalyflow.engine.constants import DEFAULT_TEMPERATURE
from catalyflow.engine.ollama_api import OllamaUnavailable, ToolCall
from catalyflow.engine.tools import CALCULATOR_TOOL, READ_URL_TOOL, calculate
from catalyflow.flowspec.model import Block, BlockType
from catalyflow.flowspec.validate import block_label
from catalyflow.runner.events import CallEvent, StepEvent, StepStatus

if TYPE_CHECKING:
    from catalyflow.engine.plan import PlannedSegment
    from catalyflow.engine.run import OnEvent

BUILTIN = {"calculator": (CALCULATOR_TOOL, "expression"), "url_reader": (READ_URL_TOOL, "url")}
LIMIT_NOTE = "已達工具呼叫上限（{limit} 次），以目前資料收尾。"
LIMIT_PROMPT = "已達工具呼叫上限，請根據目前資料直接回答。"


@dataclass
class Tool:
    name: str
    block: Block
    definition: dict[str, Any]
    param: str


def _definition(name: str, description: str, param: str, about: str) -> dict[str, Any]:
    return {"type": "function", "function": {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": {param: {"type": "string", "description": about}},
            "required": [param],
        },
    }}


def attached_tools(agent: Block, seg: "PlannedSegment") -> list[Tool]:
    """接到這個 Agent「工具」埠的積木，依積木在流程裡的順序命名。"""
    sources = {
        link.source for link in seg.spec.links
        if link.target == agent.id and link.target_port == "tools"
    }
    tools: list[Tool] = []
    names: set[str] = set()
    counts = {BlockType.AGENT: 0, BlockType.KNOWLEDGE: 0}
    for block in (b for b in seg.spec.blocks if b.id in sources):
        label = block_label(block)
        if block.type == BlockType.TOOL:
            base, param = BUILTIN[str(block.settings.get("tool_kind"))]
            name, n = base["function"]["name"], 1
            while name in names:  # 同一種工具接了兩塊以上
                n += 1
                name = f"{base['function']['name']}_{n}"
            definition = {**base, "function": {**base["function"], "name": name}}
        elif block.type == BlockType.AGENT:
            counts[BlockType.AGENT] += 1
            name, param = f"agent_{counts[BlockType.AGENT]}", "task"
            when = str(block.settings.get("when_to_use", ""))
            about = "要交代給它的工作，寫清楚需要什麼"
            definition = _definition(name, f"{label}：{when}", param, about)
        else:
            counts[BlockType.KNOWLEDGE] += 1
            name, param = f"knowledge_{counts[BlockType.KNOWLEDGE]}", "query"
            when = str(block.settings.get("when_to_use") or f"需要查「{label}」的資料時")
            definition = _definition(name, f"{label}：{when}", param, "要查詢的問題")
        names.add(name)
        tools.append(Tool(name, block, definition, param))
    return tools


def _argument(raw: dict[str, Any] | str, param: str) -> str | None:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict) or raw.get(param) in (None, ""):
        return None
    return str(raw[param])


async def _execute(tool: Tool, task: str, seg: "PlannedSegment", on_event: "OnEvent") -> str:
    block = tool.block
    if block.type == BlockType.AGENT:
        return await run_agent(block, task, seg, on_event)
    if block.type == BlockType.KNOWLEDGE:
        kb_id = str(block.settings.get("knowledge_base_id", ""))
        found = await seg.ctx.search(kb_id, task, int(block.settings.get("top_k", 4)))
        return "\n---\n".join(found) or "知識庫裡沒有找到相關資料。"
    if block.settings.get("tool_kind") == "calculator":
        return calculate(task)
    return await seg.ctx.read_url(task)


async def run_agent(block: Block, text: str, seg: "PlannedSegment", on_event: "OnEvent") -> str:
    from catalyflow.engine.run import StepEventError, humanize_error

    settings = block.settings
    model = str(settings.get("model", ""))
    temperature = float(settings.get("temperature", DEFAULT_TEMPERATURE))
    limit = seg.ctx.tool_call_limit
    messages: list[dict[str, Any]] = []
    instructions = str(settings.get("instructions", "")).strip()
    if instructions:
        messages.append({"role": "system", "content": instructions})
    messages.append({"role": "user", "content": text})
    tools = {tool.name: tool for tool in attached_tools(block, seg)}
    definitions = [tool.definition for tool in tools.values()] or None
    busy_ms: dict[str, int] = {}  # 被找過的積木 → 累計執行時間
    used = 0

    def next_seq() -> int:
        seg.call_seq[block.id] = seg.call_seq.get(block.id, 0) + 1
        return seg.call_seq[block.id]

    async def use(call: ToolCall, seq: int) -> str:
        tool = tools.get(call.name)
        if tool is None:
            message = f"沒有名為「{call.name}」的工具，可用的工具：{'、'.join(tools)}。"
            await on_event(CallEvent(block.id, call.name, seq, "failed", error=message))
            return message
        callee = tool.block.id
        task = _argument(call.arguments, tool.param)
        if task is None:
            message = f"工具參數格式不正確：需要 {tool.param}。"
            await on_event(CallEvent(block.id, callee, seq, "failed", error=message))
            return message
        await on_event(CallEvent(block.id, callee, seq, "running", task=task))
        if callee not in busy_ms:
            busy_ms[callee] = 0
            await on_event(StepEvent(callee, StepStatus.RUNNING))
        started = time.monotonic()
        try:
            result = await _execute(tool, task, seg, on_event)
        except (OllamaUnavailable, StepEventError):
            raise
        except Exception as exc:
            if tool.block.type != BlockType.AGENT:
                await on_event(CallEvent(block.id, callee, seq, "failed", error=str(exc)))
                raise
            message = f"（下屬執行失敗：{humanize_error(exc, callee)}）"
            await on_event(StepEvent(callee, StepStatus.FAILED, error=message))
            await on_event(CallEvent(block.id, callee, seq, "failed", error=message))
            return message
        elapsed = int((time.monotonic() - started) * 1000)
        busy_ms[callee] += elapsed
        await on_event(
            StepEvent(callee, StepStatus.DONE, output=result, elapsed_ms=busy_ms[callee])
        )
        await on_event(CallEvent(block.id, callee, seq, "done", result=result, elapsed_ms=elapsed))
        return result

    while True:
        reply = await seg.ctx.chat(model, messages, tools=definitions, temperature=temperature)
        if not reply.tool_calls:
            return reply.content
        calls = reply.tool_calls[: limit - used]
        messages.append({
            "role": "assistant",
            "content": reply.content,
            "tool_calls": [{"function": {"name": c.name, "arguments": c.arguments}} for c in calls],
        })
        for call in calls:
            used += 1
            result = await use(call, next_seq())
            messages.append({"role": "tool", "tool_name": call.name, "content": result})
        if used >= limit:
            note = LIMIT_NOTE.format(limit=limit)
            await on_event(CallEvent(block.id, block.id, next_seq(), "limit", result=note))
            messages.append({"role": "user", "content": LIMIT_PROMPT})
            final = await seg.ctx.chat(model, messages, tools=None, temperature=temperature)
            return final.content
