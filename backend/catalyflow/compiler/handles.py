import json
from typing import Any


def encode_handle(handle: dict[str, Any]) -> str:
    """產生 Langflow 邊上的連接埠字串：排序過的 JSON，雙引號改為 œ。"""
    return json.dumps(handle, sort_keys=True, separators=(", ", ": "), ensure_ascii=False).replace(
        '"', "œ"
    )
