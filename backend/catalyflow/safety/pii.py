"""個資遮罩：寫進資料庫或顯示的執行內容一律先經過這裡（設計文件 9.4）。"""

import re

NATIONAL_ID = "身分證字號"
MOBILE = "手機號碼"
PHONE = "電話"
EMAIL = "Email"
CARD = "信用卡號"
PII_LABELS = (NATIONAL_ID, MOBILE, PHONE, EMAIL, CARD)
# 遮罩標記：[身分證字號_1]。同一段文字中，同一個值用同一個編號，才能一對一換回原文
PII_TOKEN = re.compile(r"\[(?:" + "|".join(PII_LABELS) + r")_\d+\]")

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# 卡號：13–19 位數字，中間可用單一空格或連字號任意分組；是否為卡號再由 Luhn 檢查決定。
# 邊界只看英數字與連字號：中文緊貼卡號（「卡號4111…請確認」）也要遮罩
_CARD = re.compile(r"(?<![A-Za-z0-9_-])\d(?:[ -]?\d){12,18}(?![A-Za-z0-9_-])")
_NATIONAL_ID = re.compile(r"(?<![A-Za-z0-9])[A-Z][1289]\d{8}(?!\d)")
_MOBILE = re.compile(r"(?<![\d+])(?:\+886[-\s]?|0)9\d{2}[-\s]?\d{3}[-\s]?\d{3}(?!\d)")
_PHONE = re.compile(r"(?<![\d(])\(?0\d{1,2}\)?[-\s]?\d{3,4}[-\s]?\d{4}(?!\d)")


def _luhn_valid(digits: str) -> bool:
    total = 0
    for position, char in enumerate(reversed(digits)):
        value = int(char)
        if position % 2 == 1:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _is_card(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    return 13 <= len(digits) <= 19 and _luhn_valid(digits)


_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (EMAIL, _EMAIL),
    (CARD, _CARD),
    (NATIONAL_ID, _NATIONAL_ID),
    (MOBILE, _MOBILE),
    (PHONE, _PHONE),
)


def mask_with_originals(text: str) -> tuple[str, dict[str, str]]:
    """遮罩個資，並回傳「標記 → 原文」對照表（只放 Redis，供核准後換回原文）。"""
    originals: dict[str, str] = {}
    for label, pattern in _RULES:
        tokens: dict[str, str] = {}
        # 原文裡已經寫著的標記（例如範本文字 [Email_1]）不能重用，新編號從它們之後開始
        start = max(
            (int(n) for n in re.findall(r"\[" + re.escape(label) + r"_(\d+)\]", text)),
            default=0,
        )

        def replace(
            match: re.Match[str],
            label: str = label,
            tokens: dict[str, str] = tokens,
            start: int = start,
        ) -> str:
            value = match.group()
            if label == CARD and not _is_card(value):
                return value
            if value not in tokens:
                tokens[value] = f"[{label}_{start + len(tokens) + 1}]"
                originals[tokens[value]] = value
            return tokens[value]

        text = pattern.sub(replace, text)
    return text, originals


def mask_pii(text: str) -> str:
    """把身分證字號、手機、市話、Email、信用卡號換成帶編號的標記；其他內容不變。"""
    return mask_with_originals(text)[0]


def restore_pii(text: str, originals: dict[str, str]) -> str:
    """把仍完整保留的標記換回原文；被刪掉或改寫的標記照原樣保留。"""
    if not originals:
        return text
    return PII_TOKEN.sub(lambda m: originals.get(m.group(), m.group()), text)


def mask_optional(text: str | None) -> str | None:
    return None if text is None else mask_pii(text)
