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
        return [model["name"] for model in response.json()["models"]]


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
            models = await list_models(active)
    except httpx.HTTPError:
        return OllamaStatus(reachable=False, version=None, missing=REQUIRED_MODELS.copy(), url=url)

    installed = {with_default_tag(name) for name in models}
    missing = [name for name in REQUIRED_MODELS if with_default_tag(name) not in installed]
    return OllamaStatus(reachable=True, version=version, missing=missing, url=url)
