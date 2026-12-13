"""遮罩既有測試案例欄位，並保留既有附件的儲存名稱。

Ruling：舊測試集的案例欄位只保留遮罩值，重跑時仍可讀取原已上傳的附件。
"""

import hashlib
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from catalyflow.config import get_settings
from catalyflow.safety.pii import mask_optional

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("test_cases", sa.Column("attachment_name", sa.Text()))
    cases = sa.table(
        "test_cases",
        sa.column("id", sa.UUID()),
        sa.column("test_set_id", sa.UUID()),
        sa.column("input_text", sa.Text()),
        sa.column("input_file", sa.Text()),
        sa.column("expected", sa.Text()),
        sa.column("attachment_name", sa.Text()),
    )
    bind = op.get_bind()
    for row in bind.execute(sa.select(cases)):
        name = None
        if row.input_file is not None:
            key = hashlib.sha256(row.input_file.encode()).hexdigest()
            suffix = Path(row.input_file).suffix.lower()
            name = key + (".jpeg" if suffix == ".jpg" else suffix)
            path = get_settings().data_dir / "testsets" / str(row.test_set_id) / name
            try:
                path.chmod(0o600)
            except FileNotFoundError:
                pass
        bind.execute(cases.update().where(cases.c.id == row.id).values(
            input_text=mask_optional(row.input_text),
            input_file=mask_optional(row.input_file),
            expected=mask_optional(row.expected),
            attachment_name=name,
        ))


def downgrade() -> None:
    op.drop_column("test_cases", "attachment_name")
