import time

import pytest

from catalyflow.safety.pii import PII_LABELS, PII_TOKEN, mask_pii, mask_with_originals, restore_pii


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("身分證 A123456789。", "身分證 [身分證字號_1]。"),
        ("居留證 F812345678", "居留證 [身分證字號_1]"),
        ("手機 0912-345-678", "手機 [手機號碼_1]"),
        ("手機 0912345678 請回電", "手機 [手機號碼_1] 請回電"),
        ("call +886 912 345 678", "call [手機號碼_1]"),
        ("電話 (02)2345-6789", "電話 [電話_1]"),
        ("電話 02-2345-6789 分機 12", "電話 [電話_1] 分機 12"),
        ("寄到 test@example.com 謝謝", "寄到 [Email_1] 謝謝"),
        ("卡號 4111 1111 1111 1111", "卡號 [信用卡號_1]"),
        ("卡號 4111-1111-1111-1111", "卡號 [信用卡號_1]"),
        ("卡號 41111111 11111111", "卡號 [信用卡號_1]"),
        ("卡號 4111 111111 111111", "卡號 [信用卡號_1]"),
        ("卡號 4111-1111 1111-1111", "卡號 [信用卡號_1]"),
        ("卡號4111111111111111請確認", "卡號[信用卡號_1]請確認"),
        ("信用卡4111-1111-1111-1111到期", "信用卡[信用卡號_1]到期"),
    ],
)
def test_masks_each_kind(text, expected):
    assert mask_pii(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "合約金額 120,000 NTD",
        "簽約日期 2026-05-01",
        "發票號碼 AB-12345678",
        "卡號 4111 1111 1111 1112",
        "訂單編號 20260501123456",
        "第 3 條第 2 項",
        "序號AB4111111111111111",
        "4111111111111111X",
    ],
)
def test_leaves_ordinary_numbers_alone(text):
    assert mask_pii(text) == text


def test_labels_cover_every_mask():
    masked = mask_pii("A123456789 0912345678 (02)2345-6789 a@b.co 4111111111111111")
    assert all(f"[{label}_1]" in masked for label in PII_LABELS)
    assert len(PII_TOKEN.findall(masked)) == 5


def test_same_value_shares_a_number_and_different_values_do_not():
    masked, originals = mask_with_originals("A123456789、B223456789，再提一次 A123456789")
    assert masked == "[身分證字號_1]、[身分證字號_2]，再提一次 [身分證字號_1]"
    assert originals == {"[身分證字號_1]": "A123456789", "[身分證字號_2]": "B223456789"}


def test_restore_round_trips_and_mask_pii_matches():
    text = "王先生 A123456789，手機 0912-345-678，信箱 wang@example.com"
    masked, originals = mask_with_originals(text)
    assert masked == mask_pii(text)
    assert restore_pii(masked, originals) == text


def test_restore_keeps_tokens_the_reviewer_rewrote():
    masked, originals = mask_with_originals("身分證 A123456789，手機 0912345678")
    edited = masked.replace("[身分證字號_1]", "[身分證]").replace("，", "。請聯絡 ")
    assert restore_pii(edited, originals) == "身分證 [身分證]。請聯絡 手機 0912345678"


def test_masking_is_idempotent():
    once = mask_pii("A123456789 0912345678 a@b.co")
    assert mask_pii(once) == once


def test_long_text_is_fast():
    text = "本公司營收穩定成長，聯絡人電話 0912-345-678。" * 2500
    started = time.perf_counter()
    masked = mask_pii(text)
    assert time.perf_counter() - started < 1
    assert "0912" not in masked and len(text) > 60000


def test_literal_token_in_the_text_is_not_reused():
    text = "範本寫法是 [Email_1]，客戶來信 a@b.co"
    masked, originals = mask_with_originals(text)
    assert masked == "範本寫法是 [Email_1]，客戶來信 [Email_2]"
    assert originals == {"[Email_2]": "a@b.co"}
    assert restore_pii(masked, originals) == text
