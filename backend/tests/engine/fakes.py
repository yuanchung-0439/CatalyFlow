"""引擎測試共用的假模型、假檢索與假解析。"""

from catalyflow.engine.context import EngineContext
from catalyflow.engine.ollama_api import ChatReply, ToolCall
from catalyflow.flowspec.model import FlowSpec


class FakeChat:
    """依序回傳預先設定的回覆；用完後一律回「回答」。並記錄每次收到的參數。"""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    async def __call__(self, model, messages, tools=None, temperature=0.2, **kwargs):
        self.calls.append({"model": model, "messages": [dict(m) for m in messages],
                           "tools": tools, "temperature": temperature})
        if not self.replies:
            return ChatReply("回答")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, ChatReply) else ChatReply(reply)


def tool_reply(*calls):
    return ChatReply("", [ToolCall(name, args) for name, args in calls])


async def fake_search(kb_id, query, top_k):
    return ["甲", "乙"][:top_k]


def fake_parse(path, ocr):
    return f"解析自 {path}"


def context(chat=None, **overrides):
    services = {"search": fake_search, "parse": fake_parse, **overrides}
    return EngineContext(chat=chat or FakeChat(), **services)


def spec_of(data):
    return FlowSpec.model_validate(data)


class Events(list):
    async def __call__(self, event):
        self.append(event)

    def pairs(self):
        return [(e.block_id, e.status.value) for e in self if hasattr(e, "block_id")]
