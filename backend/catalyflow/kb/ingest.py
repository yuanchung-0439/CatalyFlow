"""知識庫文件的解析、切塊與向量寫入。

每段文字以 bge-m3 轉成向量後存進 kb_chunks；知識庫積木以 kb/search.py 檢索。
"""

import asyncio
import logging
import uuid
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, TypeVar

from sqlalchemy import delete

from catalyflow.db.models import KbChunk, KbDocument, KnowledgeBase
from catalyflow.db.session import session_factory
from catalyflow.engine import ollama_api

logger = logging.getLogger(__name__)

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150
PLAIN_TEXT = {".txt", ".md"}
EMBED_BATCH = 32
T = TypeVar("T")


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    text = text.strip()
    if not text:
        return []
    step = size - overlap
    chunks = []
    start = 0
    while True:
        chunks.append(text[start : start + size])
        if start + size >= len(text):
            return chunks
        start += step


@lru_cache
def _converter() -> Any:
    from docling.document_converter import DocumentConverter

    return DocumentConverter()


def parse_document(path: Path) -> str:
    if path.suffix.lower() in PLAIN_TEXT:
        return path.read_text(encoding="utf-8", errors="replace")
    return str(_converter().convert(str(path)).document.export_to_markdown())


async def embed_chunks(chunks: list[str]) -> list[list[float]]:
    """分批向 Ollama 取得每段文字的向量。"""
    vectors: list[list[float]] = []
    for start in range(0, len(chunks), EMBED_BATCH):
        vectors.extend(await ollama_api.embed(chunks[start : start + EMBED_BATCH]))
    return vectors


async def _finish_thread_call(operation: Callable[..., T], *args: Any) -> T:
    task = asyncio.create_task(asyncio.to_thread(operation, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # 執行緒仍會寫入資料庫，須等它結束才能釋放列鎖或刪除向量。
        await asyncio.gather(task, return_exceptions=True)
        raise


async def ingest_document(kb_id: uuid.UUID, doc_id: uuid.UUID, path: Path | str) -> int:
    """解析並寫入一份文件，回傳切塊數。一般失敗會記在文件上，取消時會重新拋出。"""
    path = Path(path)
    sessions = session_factory()
    claimed = False
    message = f"無法開始索引「{path.name}」，請確認資料庫連線後重試。"

    async def fail_document(error: str) -> None:
        async with sessions() as session:
            doc = await session.get(KbDocument, doc_id, with_for_update=True)
            if doc is not None and doc.kb_id == kb_id and (claimed or doc.status == "queued"):
                doc.status, doc.error = "failed", error
                await session.commit()

    try:
        async with sessions() as session:
            kb = await session.get(KnowledgeBase, kb_id)
            doc = await session.get(KbDocument, doc_id, with_for_update=True)
            if kb is None or doc is None or doc.kb_id != kb_id or doc.status == "processing":
                return 0
            claimed = True
            filename = doc.filename
            doc.status = "processing"
            await session.commit()

        message = f"無法解析「{filename}」，請檢查檔案是否損毀，或開啟 OCR 後重試。"
        text = await _finish_thread_call(parse_document, path)
        chunks = chunk_text(text)
        if not chunks:
            await fail_document(f"「{filename}」解析後沒有任何文字，請確認檔案內容或開啟 OCR。")
            return 0
        message = f"無法索引「{filename}」，請確認資料庫與 Ollama 正在執行後重試。"
        embeddings = await embed_chunks(chunks)

        async with sessions() as session:
            # 寫入向量與標記完成在同一個交易：文件在索引途中被刪除就什麼都不寫
            doc = await session.get(KbDocument, doc_id, with_for_update=True)
            if doc is None or doc.kb_id != kb_id:
                return 0
            await session.execute(delete(KbChunk).where(KbChunk.doc_id == doc_id))
            session.add_all(
                KbChunk(kb_id=kb_id, doc_id=doc_id, idx=i, content=chunk, embedding=vector)
                for i, (chunk, vector) in enumerate(zip(chunks, embeddings, strict=True))
            )
            doc.status, doc.chunks, doc.error = "ready", len(chunks), None
            await session.commit()
            return len(chunks)
    except asyncio.CancelledError:
        try:
            await fail_document("索引超過時間限制或被中止，請移除這份文件後重新上傳。")
        except Exception:
            logger.exception("無法儲存文件 %s 中止後的狀態", doc_id)
        raise
    except Exception:
        logger.exception("文件 %s 索引失敗", doc_id)
        await fail_document(message)
        return 0
