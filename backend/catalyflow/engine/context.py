"""引擎執行時用到的外部服務；測試可以換成假的。"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from catalyflow.engine import docparse, ollama_api, tools
from catalyflow.engine.constants import TOOL_CALL_LIMIT
from catalyflow.engine.ollama_api import ChatReply
from catalyflow.kb import search as kb_search

ChatFn = Callable[..., Awaitable[ChatReply]]  # 與 ollama_api.chat 同簽章
SearchFn = Callable[[str, str, int], Awaitable[list[str]]]
ParseFn = Callable[[str, bool], str]  # 同步，由引擎放進執行緒
ReadUrlFn = Callable[[str], Awaitable[str]]


async def _read_url(url: str) -> str:
    return await tools.read_url(url)


@dataclass
class EngineContext:
    chat: ChatFn = ollama_api.chat
    search: SearchFn = kb_search.search
    parse: ParseFn = docparse.parse_document
    read_url: ReadUrlFn = _read_url
    tool_call_limit: int = TOOL_CALL_LIMIT
