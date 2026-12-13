import pytest

from catalyflow.runner.confidence import SCORER, SOURCE_LIMIT, needs_review, score_confidence


class FakeGenerate:
    def __init__(self, answer="85"):
        self.answer = answer
        self.prompts: list[str] = []

    async def __call__(self, prompt):
        self.prompts.append(prompt)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


async def test_score_uses_the_spike_prompt():
    generate = FakeGenerate("85")
    assert await score_confidence("摘要", "原文", "回答", generate=generate) == 85
    assert generate.prompts == [SCORER.format(task="摘要", doc="原文", answer="回答")]


async def test_scorer_failure_means_no_score():
    generate = FakeGenerate(RuntimeError("Ollama 不在"))
    assert await score_confidence("t", "s", "a", generate=generate) is None


@pytest.mark.parametrize(
    ("settings", "confidence", "expected"),
    [
        ({"mode": "always"}, 100, True),
        ({"mode": "low_confidence", "threshold": 70}, 69, True),
        ({"mode": "low_confidence", "threshold": 70}, 70, False),
        ({"mode": "low_confidence", "threshold": 70}, None, True),
        ({}, 69, True),
        ({}, 70, False),
    ],
)
def test_needs_review(settings, confidence, expected):
    assert needs_review(settings, confidence) is expected


@pytest.mark.ollama
async def test_real_scorer_separates_faithful_from_mismatched_answers():
    source = "本合約由甲方與乙方簽訂，合約金額新台幣十二萬元，於交付後三十日內付款。"
    task = "用一句話摘要合約重點。"
    good = await score_confidence(task, source, "甲乙雙方簽約，金額十二萬元，交付後三十日內付款。")
    bad = await score_confidence(task, source, "本公司第三季營收成長百分之五。")
    assert good is not None and good >= 70
    assert bad is not None and bad < 70


@pytest.mark.parametrize(
    ("reply", "expected"),
    [("85", 85), (" 90。", 90), ("100分", 100), ("0", 0),
     ("-80", None), ("無法評估，原文只看到 100 字", None), ("150", None), ("八十", None)],
)
async def test_only_a_bare_score_counts(reply, expected):
    async def generate(prompt):
        return reply

    assert await score_confidence("摘要", "原文", "回答", generate=generate) == expected


async def test_truncated_source_goes_to_review_without_scoring():
    calls = []

    async def generate(prompt):
        calls.append(prompt)
        return "100"

    long_source = "字" * (SOURCE_LIMIT + 1)
    assert await score_confidence("摘要", long_source, "回答", generate=generate) is None
    assert calls == []
