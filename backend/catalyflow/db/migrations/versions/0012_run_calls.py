"""執行紀錄多一張表，記錄 Agent 每次使用工具或委派下屬。"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "run_calls",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", UUID(as_uuid=True), sa.ForeignKey("runs.id"), nullable=False,
                  index=True),
        sa.Column("caller_block", sa.String(100), nullable=False),
        sa.Column("callee_block", sa.String(100), nullable=False),
        sa.Column("seq", sa.Integer, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("task_preview", sa.Text),
        sa.Column("result_preview", sa.Text),
        sa.Column("error", sa.Text),
        sa.Column("elapsed_ms", sa.Integer),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("run_id", "caller_block", "seq"),
    )


def downgrade() -> None:
    op.drop_table("run_calls")
