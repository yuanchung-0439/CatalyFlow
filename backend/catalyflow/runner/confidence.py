"""人工審核的信心分數：另外請評審模型評分（第二階段驗證：Agent 自報的信心不可用）。"""

import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from catalyflow.config import get_settings
from catalyflow.engine.constants import JUDGE_MODEL

logger = logging.getLogger(__name__)

SOURCE_LIMIT = 6000
DEFAULT_THRESHOLD = 70
SCORER = """你是品質檢查員。請根據<原文>判斷<回答>是否忠實、完整地完成了<任務>。
只回答一個 0 到 100 的整數：100 表示完全正確且沒有遺漏，0 表示與原文不符或答非所問。

<任務>{task}</任務>
<原文>{doc}</原文>
<回答>{answer}</回答>"""
# 評審只能回一個 0–100 的整數（可加「分」或句號）；其他回答一律視為無法評分
_SCORE = re.compile(r"\s*(\d{1,3})\s*分?\s*[。.]?\s*")

Generate = Callable[[str], Awaitable[str]]


async def ollama_generate(prompt: str) -> str:
    url = get_settings().ollama_url.rstrip("/")
    body = {
        "model": JUDGE_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0, "num_predict": 6, "num_ctx": 8192},
    }
    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.post(f"{url}/api/generate", json=body)
        response.raise_for_status()
        return str(response.json()["response"])


async def score_confidence(
    task: str, source: str, answer: str, *, generate: Generate | None = None
) -> int | None:
    """回傳 0–100；評分失敗或無法解析時回傳 None（呼叫端一律送審）。"""
    if len(source) > SOURCE_LIMIT:
        # 評審看不到完整原文就無法判斷有沒有遺漏（例如後段的金額與期限），直接送審
        logger.info("原文超過 %s 字，不評分，改為送審", SOURCE_LIMIT)
        return None
    prompt = SCORER.format(task=task, doc=source, answer=answer)
    try:
        reply = await (generate or ollama_generate)(prompt)
    except Exception as exc:
        logger.warning("信心評分失敗（%s），改為送審", type(exc).__name__)
        return None
    match = _SCORE.fullmatch(reply)
    if match is None or int(match.group(1)) > 100:
        logger.warning("評審的回答不是 0–100 的分數，改為送審")
        return None
    return int(match.group(1))


def needs_review(settings: dict[str, Any], confidence: int | None) -> bool:
    if settings.get("mode") == "always":
        return True
    threshold = settings.get("threshold", DEFAULT_THRESHOLD)
    return confidence is None or confidence < threshold
