"""新增流程測試集與版本比較。"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "test_sets",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("flow_id", sa.UUID(), sa.ForeignKey("flows.id"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("input_kind", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_test_sets_flow_id", "test_sets", ["flow_id"])
    op.create_table(
        "test_cases",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("test_set_id", sa.UUID(), sa.ForeignKey("test_sets.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("input_text", sa.Text()),
        sa.Column("input_file", sa.Text()),
        sa.Column("expected", sa.Text()),
        sa.UniqueConstraint("test_set_id", "position"),
    )
    op.create_table(
        "comparisons",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("flow_id", sa.UUID(), sa.ForeignKey("flows.id"), nullable=False),
        sa.Column("test_set_id", sa.UUID(), sa.ForeignKey("test_sets.id"), nullable=False),
        sa.Column("version_a", sa.Integer(), nullable=False),
        sa.Column("version_b", sa.Integer(), nullable=False),
        sa.Column("output_block_id", sa.Text(), nullable=False),
        sa.Column("scoring", JSONB(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("summary", JSONB()),
    )
    op.create_index("ix_comparisons_flow_id", "comparisons", ["flow_id"])
    op.create_index("ix_comparisons_test_set_id", "comparisons", ["test_set_id"])
    op.create_table(
        "comparison_items",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("comparison_id", sa.UUID(), sa.ForeignKey("comparisons.id"), nullable=False),
        sa.Column("case_id", sa.UUID(), sa.ForeignKey("test_cases.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.UUID(), sa.ForeignKey("runs.id"), unique=True, nullable=False),
        sa.Column("passed", sa.Boolean()),
        sa.Column("scored", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("comparison_id", "case_id", "version"),
    )


def downgrade() -> None:
    op.drop_table("comparison_items")
    op.drop_table("comparisons")
    op.drop_table("test_cases")
    op.drop_table("test_sets")
