import json

import httpx
import pytest

from catalyflow.config import get_settings
from catalyflow.engine import ollama_api
from catalyflow.engine.ollama_api import OllamaUnavailable, ToolCall


def client_for(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_chat_returns_content_and_tool_calls():
    sent = {}

    def handler(request):
        sent.update(json.loads(request.content))
        assert request.url.path == "/api/chat"
        call = {"function": {"name": "calculator", "arguments": {"expression": "1+1"}}}
        return httpx.Response(200, json={"message": {"content": "", "tool_calls": [call]}})

    tools = [{"type": "function", "function": {"name": "calculator"}}]
    async with client_for(handler) as client:
        reply = await ollama_api.chat(
            "breeze2:8b", [{"role": "user", "content": "1+1"}], tools=tools, client=client
        )
    assert reply.tool_calls == [ToolCall("calculator", {"expression": "1+1"})]
    assert reply.content == ""
    assert sent["options"]["temperature"] == 0.2 and sent["stream"] is False
    assert sent["tools"] == tools and sent["model"] == "breeze2:8b"


async def test_chat_without_tools_sends_no_tools_field():
    sent = {}

    def handler(request):
        sent.update(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "好"}})

    async with client_for(handler) as client:
        reply = await ollama_api.chat("breeze2:8b", [], temperature=0.0, client=client)
    assert reply.content == "好" and reply.tool_calls == []
    assert "tools" not in sent and sent["options"]["temperature"] == 0.0


async def test_chat_reports_missing_model():
    async with client_for(lambda request: httpx.Response(404, json={"error": "x"})) as client:
        with pytest.raises(OllamaUnavailable) as caught:
            await ollama_api.chat("breeze2:8b", [], client=client)
    assert str(caught.value) == "模型 breeze2:8b 尚未下載，請執行 ollama pull breeze2:8b"


async def test_chat_reports_unreachable_ollama():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    async with client_for(handler) as client:
        with pytest.raises(OllamaUnavailable) as caught:
            await ollama_api.chat("breeze2:8b", [], client=client)
    url = get_settings().ollama_url
    assert str(caught.value) == f"無法連線到 Ollama（{url}），請確認 Ollama 正在執行"


async def test_chat_reports_timeout_as_slow_model():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    async with client_for(handler) as client:
        with pytest.raises(OllamaUnavailable) as caught:
            await ollama_api.chat("breeze2:8b", [], client=client)
    assert "秒內沒有回應 breeze2:8b" in str(caught.value)


async def test_embed_posts_bge_m3_and_returns_vectors():
    sent = {}

    def handler(request):
        sent.update(json.loads(request.content))
        assert request.url.path == "/api/embed"
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2], [0.3, 0.4]]})

    async with client_for(handler) as client:
        vectors = await ollama_api.embed(["甲", "乙"], client=client)
    assert sent == {"model": "bge-m3", "input": ["甲", "乙"]}
    assert vectors == [[0.1, 0.2], [0.3, 0.4]]
