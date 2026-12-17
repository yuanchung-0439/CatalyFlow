"""知識庫向量改存 kb_chunks；舊安裝的向量從 langchain_pg_embedding 搬過來。

舊表不刪：只存在於舊安裝，留著不影響功能。
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import UUID

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "kb_chunks",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("kb_id", UUID(as_uuid=True), sa.ForeignKey("knowledge_bases.id"),
                  nullable=False, index=True),
        sa.Column("doc_id", UUID(as_uuid=True),
                  sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False,
                  index=True),
        sa.Column("idx", sa.Integer, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("embedding", Vector(1024), nullable=False),
        sa.UniqueConstraint("doc_id", "idx"),
    )
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT to_regclass('langchain_pg_embedding')")).scalar() is None:
        return
    op.execute("""
        INSERT INTO kb_chunks (id, kb_id, doc_id, idx, content, embedding)
        SELECT gen_random_uuid(), kb.id, doc.id,
               substring(e.custom_id from 38)::int, e.document, e.embedding::vector(1024)
        FROM langchain_pg_embedding e
        JOIN langchain_pg_collection c ON c.uuid = e.collection_id
        JOIN knowledge_bases kb ON kb.collection = c.name
        JOIN kb_documents doc ON doc.id::text = substring(e.custom_id, 1, 36)
                             AND doc.kb_id = kb.id
        WHERE e.custom_id ~ '^[0-9a-f-]{36}-[0-9]+$'
        ON CONFLICT (doc_id, idx) DO NOTHING
    """)


def downgrade() -> None:
    op.drop_table("kb_chunks")
