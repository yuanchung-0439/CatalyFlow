"""直接呼叫本機 Ollama 的對話與向量 API。"""

from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Any

import httpx

from catalyflow.config import get_settings
from catalyflow.engine.constants import DEFAULT_TEMPERATURE, EMBEDDING_MODEL


class OllamaUnavailable(Exception):
    """連不上 Ollama、模型不存在或回應有誤；訊息是給使用者看的說明。"""


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any] | str


@dataclass
class ChatReply:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)


def _base_url() -> str:
    return get_settings().ollama_url.rstrip("/")


async def _post(
    path: str, body: dict[str, Any], model: str, client: httpx.AsyncClient | None
) -> dict[str, Any]:
    settings = get_settings()
    url = _base_url()
    context = (
        nullcontext(client)
        if client is not None
        else httpx.AsyncClient(timeout=settings.ollama_timeout_seconds)
    )
    try:
        async with context as active:
            response = await active.post(f"{url}{path}", json=body)
    except httpx.TimeoutException as exc:
        raise OllamaUnavailable(
            f"Ollama 在 {settings.ollama_timeout_seconds} 秒內沒有回應 {model}，"
            "可能正在載入模型或電腦負載過高，請稍後重新執行"
        ) from exc
    except httpx.HTTPError as exc:
        raise OllamaUnavailable(f"無法連線到 Ollama（{url}），請確認 Ollama 正在執行") from exc
    if response.status_code == 404:
        raise OllamaUnavailable(f"模型 {model} 尚未下載，請執行 ollama pull {model}")
    if response.status_code != 200:
        raise OllamaUnavailable(f"Ollama 回應錯誤（HTTP {response.status_code}）")
    try:
        data = response.json()
    except ValueError as exc:
        raise OllamaUnavailable("Ollama 回傳的格式不正確") from exc
    if not isinstance(data, dict):
        raise OllamaUnavailable("Ollama 回傳的格式不正確")
    return data


async def chat(
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    temperature: float = DEFAULT_TEMPERATURE,
    *,
    client: httpx.AsyncClient | None = None,
) -> ChatReply:
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature},
    }
    if tools:
        body["tools"] = tools
    data = await _post("/api/chat", body, model, client)
    message = data.get("message")
    if not isinstance(message, dict):
        raise OllamaUnavailable("Ollama 回傳的格式不正確")
    calls = []
    for raw in message.get("tool_calls") or []:
        function = raw.get("function") if isinstance(raw, dict) else None
        if isinstance(function, dict) and isinstance(function.get("name"), str):
            calls.append(ToolCall(function["name"], function.get("arguments") or {}))
    return ChatReply(str(message.get("content") or ""), calls)


async def embed(texts: list[str], *, client: httpx.AsyncClient | None = None) -> list[list[float]]:
    body = {"model": EMBEDDING_MODEL, "input": texts}
    data = await _post("/api/embed", body, EMBEDDING_MODEL, client)
    vectors = data.get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise OllamaUnavailable("Ollama 回傳的向量數量不正確")
    return [[float(x) for x in vector] for vector in vectors]
