"""知識庫文件的解析、切塊與向量寫入。

寫入方式與知識庫積木的檢索元件一致：langchain_community 的 PGVector，
collection 為知識庫的 collection 欄位，向量模型為 bge-m3。
"""

import asyncio
import logging
import uuid
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, TypeVar

from sqlalchemy import delete

from catalyflow.config import get_settings
from catalyflow.db.models import KbDocument, KnowledgeBase
from catalyflow.db.session import session_factory
from catalyflow.engine.constants import EMBEDDING_MODEL

logger = logging.getLogger(__name__)

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150
PLAIN_TEXT = {".txt", ".md"}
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


def chunk_ids(doc_id: uuid.UUID, count: int) -> list[str]:
    return [f"{doc_id}-{i}" for i in range(count)]


def vector_store(collection: str) -> Any:
    from langchain_community.vectorstores import PGVector
    from langchain_ollama import OllamaEmbeddings

    settings = get_settings()
    embeddings = OllamaEmbeddings(model=EMBEDDING_MODEL, base_url=settings.ollama_url)
    return PGVector(
        connection_string=settings.sync_database_url,
        embedding_function=embeddings,
        collection_name=collection,
    )


def _delete_document_vectors(store: Any, doc_id: uuid.UUID) -> None:
    rows = store.EmbeddingStore
    with store._make_session() as session:
        collection = store.get_collection(session)
        session.execute(
            delete(rows).where(
                rows.collection_id == collection.uuid, rows.custom_id.startswith(f"{doc_id}-")
            )
        )
        session.commit()


def _write_vectors(
    store: Any, doc_id: uuid.UUID, filename: str, chunks: list[str], embeddings: list[list[float]]
) -> None:
    _delete_document_vectors(store, doc_id)
    metadata = [{"doc_id": str(doc_id), "source": filename, "chunk": i} for i in range(len(chunks))]
    store.add_embeddings(chunks, embeddings, metadatas=metadata, ids=chunk_ids(doc_id, len(chunks)))


def delete_vectors(collection: str, doc_id: uuid.UUID, count: int) -> None:
    if count:
        vector_store(collection).delete(ids=chunk_ids(doc_id, count), collection_only=True)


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
    write_count = 0
    store: Any = None
    message = f"無法開始索引「{path.name}」，請確認資料庫連線後重試。"

    async def fail_document(error: str) -> None:
        discarded = False
        if write_count:
            try:
                await _finish_thread_call(_delete_document_vectors, store, doc_id)
                discarded = True
            except Exception:
                logger.exception("無法清理文件 %s 的向量", doc_id)
        async with sessions() as session:
            doc = await session.get(KbDocument, doc_id, with_for_update=True)
            if doc is not None and doc.kb_id == kb_id and (claimed or doc.status == "queued"):
                doc.status, doc.error = "failed", error
                if write_count:
                    doc.chunks = 0 if discarded else max(doc.chunks, write_count)
                await session.commit()

    try:
        async with sessions() as session:
            kb = await session.get(KnowledgeBase, kb_id)
            doc = await session.get(KbDocument, doc_id, with_for_update=True)
            if kb is None or doc is None or doc.kb_id != kb_id or doc.status == "processing":
                return 0
            claimed = True
            filename, collection = doc.filename, kb.collection
            doc.status = "processing"
            await session.commit()

        message = f"無法解析「{filename}」，請檢查檔案是否損毀，或開啟 OCR 後重試。"
        text = await asyncio.to_thread(parse_document, path)
        chunks = chunk_text(text)
        if not chunks:
            await fail_document(f"「{filename}」解析後沒有任何文字，請確認檔案內容或開啟 OCR。")
            return 0
        message = f"無法索引「{filename}」，請確認資料庫與 Ollama 正在執行後重試。"
        async with sessions() as session:
            # 舊知識庫可能尚未建立向量集合，持有列鎖時只允許一個索引作業初始化。
            await session.get(KnowledgeBase, kb_id, with_for_update=True)
            store = await _finish_thread_call(vector_store, collection)
        embeddings = await asyncio.to_thread(store.embeddings.embed_documents, chunks)
        write_count = len(chunks)
        await _finish_thread_call(_write_vectors, store, doc_id, filename, chunks, embeddings)

        async with sessions() as session:
            doc = await session.get(KbDocument, doc_id, with_for_update=True)
            if doc is not None:
                doc.status, doc.chunks, doc.error = "ready", write_count, None
                await session.commit()
                return write_count
        await _finish_thread_call(_delete_document_vectors, store, doc_id)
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
    return 0
