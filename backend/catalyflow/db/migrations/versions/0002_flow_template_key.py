"""新增內建流程的範本識別鍵。"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("flows", sa.Column("template_key", sa.Text(), nullable=True))
    op.create_unique_constraint("uq_flows_template_key", "flows", ["template_key"])


def downgrade() -> None:
    op.drop_constraint("uq_flows_template_key", "flows", type_="unique")
    op.drop_column("flows", "template_key")
