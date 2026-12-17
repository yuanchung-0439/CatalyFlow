import os
import tempfile

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://catalyflow:catalyflow@localhost:54329/catalyflow_test",
)
os.environ["CATALYFLOW_DATABASE_URL"] = TEST_DATABASE_URL
os.environ["CATALYFLOW_REDIS_URL"] = os.environ.get("TEST_REDIS_URL", "redis://localhost:63799/15")
os.environ["CATALYFLOW_DATA_DIR"] = tempfile.mkdtemp(prefix="catalyflow-test-")

import httpx  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402

from catalyflow.api.app import create_app  # noqa: E402
from catalyflow.config import get_settings  # noqa: E402
from catalyflow.db.models import Base  # noqa: E402
from catalyflow.db.session import session_factory  # noqa: E402

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="session")
def _schema():
    config = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    config.attributes["database_url"] = get_settings().sync_database_url
    command.downgrade(config, "base")
    command.upgrade(config, "head")


@pytest.fixture
async def db(_schema):
    yield session_factory()
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    async with session_factory()() as session:
        await session.execute(text(f"TRUNCATE {tables} CASCADE"))
        await session.commit()


class FakeQueue:
    def __init__(self):
        self.jobs = []

    async def enqueue(self, name, *args, defer_seconds=None):
        self.jobs.append((name, *args) if defer_seconds is None else (name, *args, defer_seconds))


@pytest.fixture
def queue():
    return FakeQueue()


@pytest.fixture
def scheduler_queue(queue, monkeypatch):
    from catalyflow import scheduler

    monkeypatch.setattr(scheduler, "get_queue", lambda: queue)
    return queue


@pytest.fixture
async def client(db, queue):
    from catalyflow.queue import get_queue

    app = create_app()
    app.dependency_overrides[get_queue] = lambda: queue
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def _ollama_available() -> bool:
    try:
        return httpx.get("http://localhost:11434/api/version", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def pytest_collection_modifyitems(config, items):
    if os.environ.get("CATALYFLOW_LIVE_OLLAMA") != "1":
        live = pytest.mark.skip(reason="設 CATALYFLOW_LIVE_OLLAMA=1 才用真的模型跑")
        for item in items:
            if "live_ollama" in item.keywords:
                item.add_marker(live)
    if _ollama_available():
        return
    skip = pytest.mark.skip(reason="Ollama 未在執行")
    for item in items:
        if "ollama" in item.keywords or "live_ollama" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _safe_guard(request, monkeypatch):
    """單元測試不呼叫真的安全模型：預設所有內容都安全（標了 ollama 的測試除外）。"""
    if "ollama" in request.keywords:
        return
    from catalyflow.safety import guard

    async def always_safe(text, client=None):
        return False

    monkeypatch.setattr(guard, "ollama_classify", always_safe)
