import uuid
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def timestamp(nullable: bool = False) -> Mapped[Any]:
    if nullable:
        return mapped_column(DateTime(timezone=True), nullable=True)
    return mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Flow(Base):
    __tablename__ = "flows"
    __table_args__ = (UniqueConstraint("template_key", name="uq_flows_template_key"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200))
    template_key: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = timestamp()
    updated_at: Mapped[datetime] = timestamp()
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    live_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("flow_versions.id", use_alter=True, name="fk_flows_live_version_id")
    )
    gate_test_set_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("test_sets.id", ondelete="SET NULL", use_alter=True,
                   name="fk_flows_gate_test_set_id")
    )
    webhook_token: Mapped[str | None] = mapped_column(String(64), unique=True)  # SHA-256


class FlowVersion(Base):
    __tablename__ = "flow_versions"
    __table_args__ = (UniqueConstraint("flow_id", "number"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    flow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flows.id"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = timestamp()


class Batch(Base):
    __tablename__ = "batches"

    id: Mapped[uuid.UUID] = uuid_pk()
    flow_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flow_versions.id"))
    created_at: Mapped[datetime] = timestamp()
    total: Mapped[int] = mapped_column(Integer)


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (UniqueConstraint("retry_of", "attempt", name="uq_runs_retry_attempt"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    flow_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flow_versions.id"), index=True)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("batches.id"), index=True)
    trigger: Mapped[str] = mapped_column(String(20), default="manual")
    attempt: Mapped[int] = mapped_column(Integer, default=1, server_default=sa.text("1"))
    retry_of: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("runs.id"))
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    input_kind: Mapped[str] = mapped_column(String(10))
    input_ref: Mapped[str] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = timestamp()
    started_at: Mapped[datetime | None] = timestamp(nullable=True)
    finished_at: Mapped[datetime | None] = timestamp(nullable=True)


class ScheduleState(Base):
    __tablename__ = "schedule_states"

    flow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flows.id"), primary_key=True)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    last_fired_at: Mapped[datetime | None] = timestamp(nullable=True)
    updated_at: Mapped[datetime] = timestamp()


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = uuid_pk()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )
    kind: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    link: Mapped[str] = mapped_column(Text)
    read_at: Mapped[datetime | None] = timestamp(nullable=True)


class RunStep(Base):
    __tablename__ = "run_steps"
    __table_args__ = (UniqueConstraint("run_id", "block_id"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"), index=True)
    block_id: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20))
    output_preview: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer)


class RunCall(Base):
    __tablename__ = "run_calls"
    __table_args__ = (UniqueConstraint("run_id", "caller_block", "seq"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"), index=True)
    caller_block: Mapped[str] = mapped_column(String(100))
    callee_block: Mapped[str] = mapped_column(String(100))
    seq: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    task_preview: Mapped[str | None] = mapped_column(Text)
    result_preview: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = timestamp()


class RunOutput(Base):
    __tablename__ = "run_outputs"

    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    block_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    content: Mapped[str] = mapped_column(Text)


class KnowledgeBase(Base):
    __tablename__ = "knowledge_bases"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200))
    collection: Mapped[str] = mapped_column(String(100), unique=True)
    created_at: Mapped[datetime] = timestamp()


class KbDocument(Base):
    __tablename__ = "kb_documents"

    id: Mapped[uuid.UUID] = uuid_pk()
    kb_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("knowledge_bases.id"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    error: Mapped[str | None] = mapped_column(Text)
    chunks: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = timestamp()


class KbChunk(Base):
    __tablename__ = "kb_chunks"
    __table_args__ = (UniqueConstraint("doc_id", "idx"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    kb_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("knowledge_bases.id"), index=True)
    doc_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("kb_documents.id", ondelete="CASCADE"), index=True
    )
    idx: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(1024))


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    kind: Mapped[str] = mapped_column(String(30), index=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    flow_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    actor: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (UniqueConstraint("run_id", "block_id"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"), index=True)
    block_id: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    content: Mapped[str] = mapped_column(Text)
    confidence: Mapped[int | None] = mapped_column(Integer)
    instructions: Mapped[str] = mapped_column(Text, default="")
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = timestamp()
    decided_at: Mapped[datetime | None] = timestamp(nullable=True)
    expires_at: Mapped[datetime] = timestamp()
    resumed_at: Mapped[datetime | None] = timestamp(nullable=True)  # 核准後的續跑已結束


class TestSet(Base):
    __tablename__ = "test_sets"

    id: Mapped[uuid.UUID] = uuid_pk()
    flow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flows.id"), index=True)
    name: Mapped[str] = mapped_column(Text)
    input_kind: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = timestamp()


class TestCase(Base):
    __tablename__ = "test_cases"
    __table_args__ = (UniqueConstraint("test_set_id", "position"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    test_set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("test_sets.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    input_text: Mapped[str | None] = mapped_column(Text)
    input_file: Mapped[str | None] = mapped_column(Text)
    attachment_name: Mapped[str | None] = mapped_column(Text)
    expected: Mapped[str | None] = mapped_column(Text)


class Comparison(Base):
    __tablename__ = "comparisons"

    id: Mapped[uuid.UUID] = uuid_pk()
    flow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flows.id"), index=True)
    test_set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("test_sets.id"), index=True)
    version_a: Mapped[int] = mapped_column(Integer)
    version_b: Mapped[int] = mapped_column(Integer)
    output_block_id: Mapped[str] = mapped_column(Text)
    scoring: Mapped[dict[str, str]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="running")
    created_at: Mapped[datetime] = timestamp()
    finished_at: Mapped[datetime | None] = timestamp(nullable=True)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class ComparisonItem(Base):
    __tablename__ = "comparison_items"
    __table_args__ = (UniqueConstraint("comparison_id", "case_id", "version"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    comparison_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("comparisons.id"))
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("test_cases.id"))
    version: Mapped[int] = mapped_column(Integer)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id"), unique=True)
    passed: Mapped[bool | None] = mapped_column(Boolean)
    scored: Mapped[bool] = mapped_column(Boolean, default=False)


class VersionPromotion(Base):
    __tablename__ = "version_promotions"

    id: Mapped[uuid.UUID] = uuid_pk()
    flow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flows.id"), index=True)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("flow_versions.id"), index=True)
    created_at: Mapped[datetime] = timestamp()
    forced: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str | None] = mapped_column(Text)
    comparison_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("comparisons.id"))
