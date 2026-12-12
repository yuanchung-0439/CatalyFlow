from collections.abc import AsyncIterator
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException

from catalyflow import __version__
from catalyflow.config import get_settings
from catalyflow.ollama import OllamaStatus, check_ollama, list_models

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


async def get_ollama_client() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(timeout=5) as client:
        yield client


@router.get("/system/ollama")
async def ollama_status(
    client: Annotated[httpx.AsyncClient, Depends(get_ollama_client)],
) -> OllamaStatus:
    return await check_ollama(client)


@router.get("/system/models")
async def ollama_models(
    client: Annotated[httpx.AsyncClient, Depends(get_ollama_client)],
) -> dict[str, list[str]]:
    try:
        return {"models": await list_models(client)}
    except httpx.HTTPError as exc:
        url = get_settings().ollama_url
        raise HTTPException(
            status_code=503,
            detail=f"無法連線到 Ollama（{url}），請確認 Ollama 正在執行",
        ) from exc
