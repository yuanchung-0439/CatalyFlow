import os
import uuid

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy import text as sql

from catalyflow.config import get_settings


def test_migration_copies_existing_langchain_vectors(db):
    config = Config(os.path.join(os.path.dirname(os.path.dirname(__file__)), "alembic.ini"))
    url = get_settings().sync_database_url
    config.attributes["database_url"] = url
    command.downgrade(config, "0010")
    engine = create_engine(url)
    kb_id, doc_id, gone_id, collection_id = (uuid.uuid4() for _ in range(4))
    embedding = "[" + ",".join(["0.5"] + ["0"] * 1023) + "]"
    try:
        with engine.begin() as conn:
            conn.execute(sql("CREATE EXTENSION IF NOT EXISTS vector"))
            conn.execute(sql("DROP TABLE IF EXISTS langchain_pg_embedding, "
                             "langchain_pg_collection"))
            conn.execute(sql("CREATE TABLE langchain_pg_collection "
                             "(name varchar, cmetadata json, uuid uuid PRIMARY KEY)"))
            conn.execute(sql("CREATE TABLE langchain_pg_embedding (collection_id uuid "
                             "REFERENCES langchain_pg_collection(uuid) ON DELETE CASCADE, "
                             "embedding vector, document varchar, cmetadata json, "
                             "custom_id varchar, uuid uuid PRIMARY KEY)"))
            conn.execute(sql("INSERT INTO knowledge_bases (id, name, collection, created_at) "
                             "VALUES (:id, '合約', :c, now())"),
                         {"id": kb_id, "c": f"kb_{kb_id.hex}"})
            conn.execute(sql("INSERT INTO kb_documents (id, kb_id, filename, status, chunks, "
                             "created_at) VALUES (:id, :kb, 'a.txt', 'ready', 4, now())"),
                         {"id": doc_id, "kb": kb_id})
            conn.execute(sql("INSERT INTO langchain_pg_collection (uuid, name) VALUES (:u, :n)"),
                         {"u": collection_id, "n": f"kb_{kb_id.hex}"})
            for custom_id, document in ((f"{doc_id}-3", "租金五萬元"), (f"{gone_id}-0", "已刪")):
                conn.execute(sql("INSERT INTO langchain_pg_embedding (uuid, collection_id, "
                                 "embedding, document, custom_id) VALUES (:id, :c, "
                                 "CAST(:e AS vector), :d, :cid)"),
                             {"id": uuid.uuid4(), "c": collection_id, "e": embedding,
                              "d": document, "cid": custom_id})
        command.upgrade(config, "head")
        with engine.begin() as conn:
            rows = conn.execute(sql("SELECT kb_id, doc_id, idx, content, embedding::text "
                                    "FROM kb_chunks")).all()
    finally:
        command.upgrade(config, "head")
        with engine.begin() as conn:
            conn.execute(sql("DROP TABLE IF EXISTS langchain_pg_embedding, "
                             "langchain_pg_collection"))
            conn.execute(sql("TRUNCATE kb_chunks, kb_documents, knowledge_bases CASCADE"))
        engine.dispose()
    assert len(rows) == 1
    kb, doc, idx, content, stored = rows[0]
    assert (kb, doc, idx, content) == (kb_id, doc_id, 3, "租金五萬元")
    assert stored.startswith("[0.5,0,")
