from contextlib import nullcontext

import httpx
from pydantic import BaseModel

from catalyflow.config import get_settings

REQUIRED_MODELS = ["breeze2:8b", "qwen3:4b-instruct", "bge-m3"]


class OllamaStatus(BaseModel):
    reachable: bool
    version: str | None
    missing: list[str]
    url: str


async def list_models(client: httpx.AsyncClient | None = None) -> list[str]:
    url = get_settings().ollama_url.rstrip("/")
    client_context = nullcontext(client) if client is not None else httpx.AsyncClient(timeout=5)
    async with client_context as active:
        response = await active.get(f"{url}/api/tags")
        response.raise_for_status()
        try:
            models = response.json()["models"]
            if not isinstance(models, list):
                raise TypeError("模型清單必須是陣列。")
            names = [model["name"] for model in models]
            if any(not isinstance(name, str) or not name.strip() for name in names):
                raise ValueError("模型名稱必須是非空白文字。")
        except (KeyError, ValueError, TypeError) as exc:
            raise httpx.DecodingError(
                "Ollama 回傳的模型清單格式不正確，請確認 Ollama 版本並重新啟動。",
                request=response.request,
            ) from exc
        return names


def with_default_tag(name: str) -> str:
    return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"


async def check_ollama(client: httpx.AsyncClient | None = None) -> OllamaStatus:
    url = get_settings().ollama_url
    client_context = nullcontext(client) if client is not None else httpx.AsyncClient(timeout=5)
    try:
        async with client_context as active:
            response = await active.get(f"{url.rstrip('/')}/api/version")
            response.raise_for_status()
            version = response.json()["version"]
            if not isinstance(version, str) or not version.strip():
                raise ValueError("Ollama 版本必須是非空白文字。")
            models = await list_models(active)
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        return OllamaStatus(reachable=False, version=None, missing=REQUIRED_MODELS.copy(), url=url)

    installed = {with_default_tag(name) for name in models}
    missing = [name for name in REQUIRED_MODELS if with_default_tag(name) not in installed]
    return OllamaStatus(reachable=True, version=version, missing=missing, url=url)
