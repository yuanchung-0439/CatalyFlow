import httpx
import pytest

from catalyflow.api.app import create_app


@pytest.fixture
async def client():
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def _ollama_available() -> bool:
    try:
        return httpx.get("http://localhost:11434/api/version", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def pytest_collection_modifyitems(config, items):
    if _ollama_available():
        return
    skip = pytest.mark.skip(reason="Ollama 未在執行")
    for item in items:
        if "ollama" in item.keywords:
            item.add_marker(skip)
