"""產生編譯器使用的 Langflow 元件目錄快照。

只保留 CatalyFlow 積木會展開到的元件，讓編譯結果不依賴執行環境中的元件掃描。
升級 lfx 後重新執行：uv run python scripts/snapshot_components.py
"""

import asyncio
import json
from pathlib import Path

from lfx.interface.components import get_and_cache_all_types_dict
from lfx.services.deps import get_settings_service

LANGFLOW_VERSION = "1.9.1"
COMPONENTS = [
    "Agent",
    "CalculatorComponent",
    "ChatInput",
    "ChatOutput",
    "ConditionalRouter",
    "DoclingInline",
    "ExportDoclingDocument",
    "OllamaEmbeddings",
    "OllamaModel",
    "ParserComponent",
    "Prompt Template",
    "URLComponent",
    "pgvector",
]
OUTPUT = Path(__file__).resolve().parents[1] / "catalyflow" / "compiler" / "catalog"


async def main() -> None:
    all_types = await get_and_cache_all_types_dict(get_settings_service())
    flat = {name: comp for category in all_types.values() for name, comp in category.items()}
    missing = [name for name in COMPONENTS if name not in flat]
    if missing:
        raise SystemExit(f"元件目錄中找不到：{', '.join(missing)}")
    snapshot = {name: flat[name] for name in COMPONENTS}
    path = OUTPUT / f"langflow-{LANGFLOW_VERSION}.json"
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    print(f"已寫入 {path.name}：{len(snapshot)} 個元件")


if __name__ == "__main__":
    asyncio.run(main())
