"""新增排程狀態、執行重試欄位與通知。"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from catalyflow.flowspec.schedule import protect_schedule_text

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("attempt", sa.Integer(), server_default="1", nullable=False))
    op.add_column("runs", sa.Column("retry_of", sa.UUID(), nullable=True))
    op.create_foreign_key("fk_runs_retry_of", "runs", "runs", ["retry_of"], ["id"])
    op.create_unique_constraint("uq_runs_retry_attempt", "runs", ["retry_of", "attempt"])
    op.create_table(
        "schedule_states",
        sa.Column("flow_id", sa.UUID(), sa.ForeignKey("flows.id"), primary_key=True),
        sa.Column("paused", sa.Boolean(), nullable=False),
        sa.Column("last_fired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "notifications",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("link", sa.Text(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_notifications_created_at", "notifications", ["created_at"])
    versions = sa.table("flow_versions", sa.column("id", sa.UUID()), sa.column("spec", JSONB))
    bind = op.get_bind()
    rows = bind.execute(
        sa.select(versions).where(
            versions.c.spec.contains({"blocks": [{"type": "schedule"}]}),
        )
    ).all()
    for version_id, spec in rows:
        if protect_schedule_text(version_id, spec):
            bind.execute(versions.update().where(versions.c.id == version_id).values(spec=spec))


def downgrade() -> None:
    op.drop_table("notifications")
    op.drop_table("schedule_states")
    op.drop_constraint("uq_runs_retry_attempt", "runs", type_="unique")
    op.drop_constraint("fk_runs_retry_of", "runs", type_="foreignkey")
    op.drop_column("runs", "retry_of")
    op.drop_column("runs", "attempt")
