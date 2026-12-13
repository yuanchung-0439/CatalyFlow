"""新增上線版、上線紀錄與 Webhook token；既有流程以最新版作為上線版。"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("flows", sa.Column("live_version_id", sa.UUID(), nullable=True))
    op.add_column("flows", sa.Column("gate_test_set_id", sa.UUID(), nullable=True))
    op.add_column("flows", sa.Column("webhook_token", sa.String(length=64), nullable=True))
    op.create_foreign_key(
        "fk_flows_live_version_id", "flows", "flow_versions", ["live_version_id"], ["id"]
    )
    op.create_foreign_key(
        "fk_flows_gate_test_set_id", "flows", "test_sets", ["gate_test_set_id"], ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint("uq_flows_webhook_token", "flows", ["webhook_token"])
    op.create_table(
        "version_promotions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("flow_id", sa.UUID(), nullable=False),
        sa.Column("version_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("forced", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("comparison_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["flow_id"], ["flows.id"]),
        sa.ForeignKeyConstraint(["version_id"], ["flow_versions.id"]),
        sa.ForeignKeyConstraint(["comparison_id"], ["comparisons.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_version_promotions_flow_id", "version_promotions", ["flow_id"])
    op.create_index("ix_version_promotions_version_id", "version_promotions", ["version_id"])
    # 第二階段之前沒有上線版的概念，手動執行一向用最新版，所以既有流程以最新版上線
    op.execute(
        """
        UPDATE flows SET live_version_id = latest.id
        FROM (SELECT DISTINCT ON (flow_id) id, flow_id FROM flow_versions
              ORDER BY flow_id, number DESC) AS latest
        WHERE latest.flow_id = flows.id
        """
    )


def downgrade() -> None:
    op.drop_table("version_promotions")
    op.drop_constraint("uq_flows_webhook_token", "flows", type_="unique")
    op.drop_constraint("fk_flows_gate_test_set_id", "flows", type_="foreignkey")
    op.drop_constraint("fk_flows_live_version_id", "flows", type_="foreignkey")
    op.drop_column("flows", "webhook_token")
    op.drop_column("flows", "gate_test_set_id")
    op.drop_column("flows", "live_version_id")
