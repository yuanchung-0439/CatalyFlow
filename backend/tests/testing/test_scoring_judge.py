from catalyflow.engine import ollama_api
from catalyflow.engine.constants import JUDGE_MODEL
from catalyflow.engine.ollama_api import ChatReply
from catalyflow.testing import scoring


def test_judge_answer_asks_the_judge_model_at_zero_temperature(monkeypatch):
    sent = {}

    async def chat(model, messages, tools=None, temperature=0.2, **kwargs):
        sent.update(model=model, messages=messages, temperature=temperature)
        return ChatReply("是")

    monkeypatch.setattr(ollama_api, "chat", chat)
    assert scoring.judge_answer("六", "6", question="2*3") == "是"
    assert sent["model"] == JUDGE_MODEL and sent["temperature"] == 0.0
    assert [m["role"] for m in sent["messages"]] == ["system", "user"]
    assert '"預期結果": "6"' in sent["messages"][1]["content"]
