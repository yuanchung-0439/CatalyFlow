"""把既有執行紀錄中的個資換成遮罩標記。

只能單向：遮罩後無法還原原文，downgrade 不做任何事。
"""

import sqlalchemy as sa
from alembic import op

from catalyflow.safety.pii import mask_pii

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

COLUMNS = [
    ("runs", "id", "input_ref", "input_kind = 'text'"),
    ("runs", "id", "error", None),
    ("run_steps", "id", "output_preview", None),
    ("run_steps", "id", "error", None),
]


def upgrade() -> None:
    bind = op.get_bind()
    for table, key, column, condition in COLUMNS:
        where = f" AND {condition}" if condition else ""
        rows = bind.execute(
            sa.text(f"SELECT {key}, {column} FROM {table} WHERE {column} IS NOT NULL{where}")
        )
        for row_id, value in rows.all():
            masked = mask_pii(value)
            if masked != value:
                bind.execute(
                    sa.text(f"UPDATE {table} SET {column} = :value WHERE {key} = :id"),
                    {"value": masked, "id": row_id},
                )
    outputs = bind.execute(sa.text("SELECT run_id, block_id, content FROM run_outputs"))
    for run_id, block_id, content in outputs.all():
        masked = mask_pii(content)
        if masked != content:
            bind.execute(
                sa.text(
                    "UPDATE run_outputs SET content = :value "
                    "WHERE run_id = :run AND block_id = :block"
                ),
                {"value": masked, "run": run_id, "block": block_id},
            )


def downgrade() -> None:
    pass
