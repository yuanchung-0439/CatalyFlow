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


@pytest.mark.parametrize(
    ("answer", "expected"), [("100", 100), ("分數：150", 100), (" 0", 0), ("無法判斷", None)]
)
async def test_score_parses_the_first_integer(answer, expected):
    assert await score_confidence("t", "s", "a", generate=FakeGenerate(answer)) == expected


async def test_scorer_failure_means_no_score():
    generate = FakeGenerate(RuntimeError("Ollama 不在"))
    assert await score_confidence("t", "s", "a", generate=generate) is None


async def test_long_source_is_truncated_and_marked():
    generate = FakeGenerate("90")
    await score_confidence("t", "字" * 9000, "a", generate=generate)
    assert "字" * SOURCE_LIMIT + "（原文已截短）</原文>" in generate.prompts[0]
    assert "字" * (SOURCE_LIMIT + 1) not in generate.prompts[0]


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
