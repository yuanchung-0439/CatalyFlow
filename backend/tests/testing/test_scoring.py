import pytest


@pytest.mark.parametrize(
    ("mode", "output", "expected", "passed"),
    [
        ("exact", "  合格\n", "\t合格 ", True),
        ("exact", "不合格", "合格", False),
        ("contains", "結果：合格。", "  合格\n", True),
        ("contains", "結果：退件。", "合格", False),
        ("exact", "flow@example.com", "other@example.com", False),
        ("exact", "flow@example.com", "flow@example.com", True),
        ("contains", "Email 是 flow@example.com", "other@example.com", False),
        ("contains", "Email 是 flow@example.com", "flow@example.com", True),
    ],
)
def test_score_text(mode, output, expected, passed):
    from catalyflow.testing.scoring import score_output

    assert score_output(mode, output, expected) is passed


@pytest.mark.parametrize(("answer", "passed"), [("是，符合", True), ("否", False)])
def test_score_judge_receives_trimmed_originals(answer, passed):
    from catalyflow.testing.scoring import score_output

    def judge(output, expected):
        assert output == "聯絡 flow@example.com"
        assert expected == "提供 0912-345-678"
        return answer

    assert score_output(
        "judge", " 聯絡 flow@example.com ", "\n提供 0912-345-678\n", judge=judge,
    ) is passed
