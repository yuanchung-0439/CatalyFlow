"""第三階段起整個 repo 不再依賴或提到舊的流程引擎。"""

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# 拆開組字，避免掃到這個測試檔自己
PATTERN = re.compile("lang" + "flow|\\bl" + "fx\\b", re.IGNORECASE)


def test_repository_has_no_old_engine_traces():
    files = subprocess.run(
        ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    hits = [
        f for f in files
        if (REPO / f).is_file() and PATTERN.search((REPO / f).read_text(errors="ignore"))
    ]
    assert hits == []
