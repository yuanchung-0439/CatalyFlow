"""知識庫文件的解析、切塊與向量寫入。

寫入方式與知識庫積木的檢索元件一致：langchain_community 的 PGVector，
collection 為知識庫的 collection 欄位，向量模型為 bge-m3。
"""

import asyncio
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

from catalyflow.compiler.expand import EMBEDDING_MODEL
from catalyflow.config import get_settings
from catalyflow.db.models import KbDocument, KnowledgeBase
from catalyflow.db.session import session_factory
from catalyflow.runner.segment_runner import humanize_error

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150
PLAIN_TEXT = {".txt", ".md"}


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


def _write_vectors(collection: str, doc_id: uuid.UUID, filename: str, chunks: list[str]) -> None:
    store = vector_store(collection)
    metadata = [{"doc_id": str(doc_id), "source": filename, "chunk": i} for i in range(len(chunks))]
    store.add_texts(chunks, metadatas=metadata, ids=chunk_ids(doc_id, len(chunks)))


def delete_vectors(collection: str, doc_id: uuid.UUID, count: int) -> None:
    if count:
        vector_store(collection).delete(ids=chunk_ids(doc_id, count))


async def ingest_document(kb_id: uuid.UUID, doc_id: uuid.UUID, path: Path | str) -> int:
    """解析並寫入一份文件，回傳切塊數。失敗時把原因記在文件上，不拋出例外。"""
    path = Path(path)
    sessions = session_factory()
    async with sessions() as session:
        kb = await session.get(KnowledgeBase, kb_id)
        doc = await session.get(KbDocument, doc_id)
        if kb is None or doc is None:
            return 0
        collection, filename = kb.collection, doc.filename
        doc.status = "processing"
        await session.commit()

    try:
        text = await asyncio.to_thread(parse_document, path)
        chunks = chunk_text(text)
        if not chunks:
            raise ValueError(f"「{filename}」解析後沒有任何文字，請確認檔案內容或開啟 OCR。")
        await asyncio.to_thread(_write_vectors, collection, doc_id, filename, chunks)
    except Exception as exc:  # noqa: BLE001 - 失敗原因要記在文件上給使用者看
        message = str(exc) if isinstance(exc, ValueError) else humanize_error(exc, "")
        async with sessions() as session:
            doc = await session.get(KbDocument, doc_id)
            if doc is not None:
                doc.status, doc.error = "failed", message
                await session.commit()
        return 0

    async with sessions() as session:
        doc = await session.get(KbDocument, doc_id)
        if doc is not None:
            doc.status, doc.chunks, doc.error = "ready", len(chunks), None
            await session.commit()
    return len(chunks)
