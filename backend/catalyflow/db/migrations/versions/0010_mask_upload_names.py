"""遮罩第一階段上傳檔的檔名：檔案路徑寫在 runs.input_ref，0003 只處理了文字輸入。

磁碟上的檔案一併改名，路徑才會一致；檔案已不存在時只改紀錄。只能單向，downgrade 不做任何事。
"""

from pathlib import Path

import sqlalchemy as sa
from alembic import op

from catalyflow.uploads import stored_filename

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, input_ref FROM runs WHERE input_kind = 'file'"))
    for run_id, ref in rows.all():
        path = Path(ref)
        masked = path.with_name(stored_filename(path.name))
        if masked == path:
            continue
        if path.exists() and not masked.exists():
            path.rename(masked)
        bind.execute(
            sa.text("UPDATE runs SET input_ref = :value WHERE id = :id"),
            {"value": str(masked), "id": run_id},
        )


def downgrade() -> None:
    pass
