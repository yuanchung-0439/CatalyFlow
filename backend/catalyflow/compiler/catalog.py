import copy
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

LANGFLOW_VERSION = "1.9.1"
CATALOG_PATH = Path(__file__).parent / "catalog" / f"langflow-{LANGFLOW_VERSION}.json"


@lru_cache
def load_catalog() -> dict[str, dict[str, Any]]:
    return json.loads(CATALOG_PATH.read_text())


def component(name: str) -> dict[str, Any]:
    """回傳元件定義的深拷貝，呼叫端可以自由修改。"""
    return copy.deepcopy(load_catalog()[name])
