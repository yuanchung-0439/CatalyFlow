import uuid
from contextlib import asynccontextmanager

import httpx
import pytest

from catalyflow.api.app import create_app
from catalyflow.api.system import get_ollama_client
from catalyflow.config import get_settings
from catalyflow.ollama import REQUIRED_MODELS, check_ollama, list_models
from catalyflow.runner import pipeline
from catalyflow.runner.pipeline import execute_run
from tests.specs import echo_spec, text_spec

MODELS = ["breeze2:8b", "bge-m3:latest"]


def ollama_response(request: httpx.Request) -> httpx.Response:
    assert request.method == "GET"
    assert str(request.url) == f"{get_settings().ollama_url.rstrip('/')}{request.url.path}"
    if request.url.path == "/api/version":
        return httpx.Response(200, json={"version": "0.6.0"})
    assert request.url.path == "/api/tags"
    return httpx.Response(200, json={"models": [{"name": name} for name in MODELS]})


def connection_refused(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("連線遭拒", request=request)


@asynccontextmanager
async def api_client(handler):
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
        app.dependency_overrides[get_ollama_client] = lambda: mock_client
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client


async def test_check_ollama_reports_only_missing_models():
    async with httpx.AsyncClient(transport=httpx.MockTransport(ollama_response)) as client:
        status = await check_ollama(client)

    assert status.reachable is True
    assert status.version == "0.6.0"
    assert status.missing == ["qwen3:4b-instruct"]
    assert status.url == get_settings().ollama_url


async def test_ollama_connection_refused():
    async with httpx.AsyncClient(transport=httpx.MockTransport(connection_refused)) as client:
        status = await check_ollama(client)
        with pytest.raises(httpx.ConnectError, match="連線遭拒"):
            await list_models(client)

    assert status.reachable is False
    assert status.version is None
    assert status.missing == REQUIRED_MODELS
    assert status.url == get_settings().ollama_url


async def test_check_ollama_times_out_listing_models():
    def tags_timeout(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            raise httpx.ReadTimeout("讀取模型清單逾時", request=request)
        return ollama_response(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(tags_timeout)) as client:
        status = await check_ollama(client)

    assert status.reachable is False
    assert status.version is None
    assert status.missing == REQUIRED_MODELS


async def test_system_models_returns_model_names():
    async with api_client(ollama_response) as client:
        response = await client.get("/api/system/models")

    assert response.status_code == 200
    assert response.json() == {"models": MODELS}


async def test_system_models_returns_503_when_connection_is_refused():
    async with api_client(connection_refused) as client:
        response = await client.get("/api/system/models")

    assert response.status_code == 503
    url = get_settings().ollama_url
    assert response.json() == {"detail": f"無法連線到 Ollama（{url}），請確認 Ollama 正在執行"}


async def test_system_ollama_returns_status():
    async with api_client(ollama_response) as client:
        response = await client.get("/api/system/ollama")

    assert response.status_code == 200
    assert response.json() == {
        "reachable": True,
        "version": "0.6.0",
        "missing": ["qwen3:4b-instruct"],
        "url": get_settings().ollama_url,
    }


@pytest.mark.parametrize("payload", [{}, {"version": 123}, None])
async def test_ollama_status_handles_malformed_version(payload):
    def malformed(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json=payload) if payload is not None else httpx.Response(200)
        return ollama_response(request)

    async with api_client(malformed) as client:
        response = await client.get("/api/system/ollama")
    assert response.status_code == 200
    assert response.json()["reachable"] is False
    assert response.json()["missing"] == REQUIRED_MODELS


@pytest.mark.parametrize("payload", [{}, {"models": None}, {"models": [{"name": 123}]}, None])
async def test_ollama_endpoints_handle_malformed_models(payload):
    def malformed(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json=payload) if payload is not None else httpx.Response(200)
        return ollama_response(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(malformed)) as client:
        with pytest.raises(httpx.HTTPError):
            await list_models(client)
    async with api_client(malformed) as client:
        status = await client.get("/api/system/ollama")
        models = await client.get("/api/system/models")
    assert status.status_code == 200 and status.json()["reachable"] is False
    assert models.status_code == 503 and "無法連線到 Ollama" in models.json()["detail"]


async def create_run(client, spec):
    flow = (await client.post("/api/flows", json={"name": "f", "spec": spec})).json()
    response = await client.post(f"/api/flows/{flow['id']}/runs", json={"text": "你好"})
    return uuid.UUID(response.json()["run_ids"][0])


async def test_run_fails_fast_when_ollama_unreachable(client, queue, monkeypatch):
    run_id = await create_run(client, text_spec())
    monkeypatch.setattr(get_settings(), "ollama_url", "http://127.0.0.1:9")

    async def must_not_run(*args, **kwargs):
        raise AssertionError("不應送進 lfx")

    await execute_run(run_id, runner=must_not_run)
    detail = (await client.get(f"/api/runs/{run_id}")).json()
    assert detail["status"] == "failed"
    assert "無法連線到 Ollama（http://127.0.0.1:9）" in detail["error"]
    # 文字輸入要先經過提示注入檢查，所以第一個需要模型的是開始積木
    assert [(s["block_id"], s["status"]) for s in detail["steps"]] == [("in", "failed")]


async def test_run_fails_fast_when_model_missing(client, queue, monkeypatch):
    run_id = await create_run(client, text_spec(model="no-such-model:1b"))

    async def fake_models(client=None):
        return ["qwen3:4b-instruct", "bge-m3:latest"]

    monkeypatch.setattr(pipeline, "list_models", fake_models)
    await execute_run(run_id, runner=None)
    detail = (await client.get(f"/api/runs/{run_id}")).json()
    assert detail["status"] == "failed"
    assert detail["error"] == "模型 no-such-model:1b 尚未下載，請執行 ollama pull no-such-model:1b"
    assert detail["steps"][0]["block_id"] == "ag"


async def test_flow_without_agents_still_needs_ollama_for_the_safety_check(
    client, queue, monkeypatch
):
    run_id = await create_run(client, echo_spec())
    monkeypatch.setattr(get_settings(), "ollama_url", "http://127.0.0.1:9")
    await execute_run(run_id)
    detail = (await client.get(f"/api/runs/{run_id}")).json()
    assert detail["status"] == "failed"
    assert "無法連線到 Ollama（http://127.0.0.1:9）" in detail["error"]
    assert "這個流程需要的模型：qwen3:4b-instruct" in detail["error"]


def test_models_needed_covers_agent_knowledge_and_judge():
    from catalyflow.flowspec.model import FlowSpec
    from tests.specs import block, link

    spec = FlowSpec.model_validate({
        "blocks": [block("in", "input", kind="text"),
                   block("kb", "knowledge", knowledge_base_id="k"),
                   block("c", "condition", mode="llm_judge", value="是合約"),
                   block("ag", "agent", instructions="x", model="breeze2:8b"),
                   block("out", "output")],
        "links": [link("in", "kb"), link("kb", "c"), link("c", "ag", "true"), link("ag", "out")],
    })
    assert pipeline.models_needed(spec) == [
        ("in", "qwen3:4b-instruct"), ("kb", "bge-m3"), ("c", "qwen3:4b-instruct"),
        ("ag", "breeze2:8b")]
