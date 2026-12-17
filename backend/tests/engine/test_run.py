import json
from pathlib import Path

import httpx

from catalyflow.engine.constants import JUDGE_MODEL
from catalyflow.engine.ollama_api import OllamaUnavailable
from catalyflow.engine.plan import plan_flow
from catalyflow.engine.run import run_segment
from tests.engine.fakes import Events, FakeChat, context, spec_of
from tests.specs import block, link, text_spec

TEMPLATES = Path(__file__).resolve().parents[3] / "templates"


async def test_text_flow_runs_agent_and_records_output():
    spec = spec_of({
        "blocks": [block("in", "input", kind="text"),
                   block("ag", "agent", instructions="說明", model="breeze2:8b"),
                   block("reply", "output")],
        "links": [link("in", "ag"), link("ag", "reply")],
    })
    chat = FakeChat("回答")
    [segment] = plan_flow(spec, context(chat))
    events = Events()
    result = await run_segment(segment, "問題", events)
    assert result.outputs == {"reply": "回答"} and result.failed_block is None
    assert events.pairs() == [("in", "running"), ("in", "done"), ("ag", "running"),
                              ("ag", "done"), ("reply", "running"), ("reply", "done")]
    assert chat.calls[0]["model"] == "breeze2:8b"
    assert chat.calls[0]["messages"] == [{"role": "system", "content": "說明"},
                                         {"role": "user", "content": "問題"}]


def branch_spec(mode="contains", value="合約"):
    return spec_of({
        "blocks": [block("in", "input", kind="text"),
                   block("c", "condition", mode=mode, value=value),
                   block("yes", "agent", instructions="是", model="breeze2:8b"),
                   block("no", "agent", instructions="否", model="breeze2:8b"),
                   block("o1", "output"), block("o2", "output")],
        "links": [link("in", "c"), link("c", "yes", source_port="true"),
                  link("c", "no", source_port="false"), link("yes", "o1"), link("no", "o2")],
    })


async def test_condition_runs_only_the_taken_branch():
    [segment] = plan_flow(branch_spec(), context())
    events = Events()
    result = await run_segment(segment, "這是一份合約", events)
    touched = {block_id for block_id, _ in events.pairs()}
    assert "yes" in touched and "no" not in touched and "o2" not in touched
    assert result.outputs == {"o1": "回答"}


async def test_condition_equals_ignores_case_and_spaces():
    [segment] = plan_flow(branch_spec("equals", "OK"), context())
    result = await run_segment(segment, "  ok ", Events())
    assert list(result.outputs) == ["o1"]


async def test_llm_judge_uses_judge_model_at_zero_temperature():
    chat = FakeChat("否。")
    [segment] = plan_flow(branch_spec("llm_judge", "是不是合約"), context(chat))
    result = await run_segment(segment, "內容", Events())
    assert chat.calls[0]["model"] == JUDGE_MODEL and chat.calls[0]["temperature"] == 0.0
    assert "條件：是不是合約" in chat.calls[0]["messages"][0]["content"]
    assert list(result.outputs) == ["o2"]


def doc_spec_with_gate():
    return spec_of({
        "blocks": [block("in", "input", kind="file"), block("parse", "doc_parse"),
                   block("ag", "agent", instructions="摘要", model="breeze2:8b"),
                   block("out", "output")],
        "links": [link("in", "parse"), link("parse", "ag"), link("ag", "out")],
    })


async def test_doc_parse_runs_in_a_thread_and_hands_off_text():
    import threading

    seen = []

    def parse(path, ocr):
        seen.append((threading.current_thread() is threading.main_thread(), ocr))
        return "合約全文"

    segments = plan_flow(doc_spec_with_gate(), context(parse=parse))
    result = await run_segment(segments[0], "/data/合約.pdf", Events())
    assert result.handoffs == {"parse": "合約全文"} and seen == [(False, False)]
    second = await run_segment(segments[1], "合約全文", Events())
    assert second.outputs == {"out": "回答"}


async def test_doc_parse_failure_names_the_file():
    def parse(path, ocr):
        raise RuntimeError("壞檔")

    segments = plan_flow(doc_spec_with_gate(), context(parse=parse))
    events = Events()
    result = await run_segment(segments[0], "/data/壞掉.pdf", events)
    assert result.failed_block == "parse"
    assert result.error == "無法解析「壞掉.pdf」，請檢查檔案是否損毀，或開啟 OCR 後重試。"
    assert events.pairs()[-1] == ("parse", "failed") and events[-1].error == result.error


async def test_knowledge_block_builds_the_reference_prompt():
    spec = spec_of({
        "blocks": [block("in", "input", kind="text"),
                   block("kb", "knowledge", knowledge_base_id="k1", top_k=2),
                   block("out", "output")],
        "links": [link("in", "kb"), link("kb", "out")],
    })
    [segment] = plan_flow(spec, context())
    result = await run_segment(segment, "什麼是積木？", Events())
    expected = "以下是知識庫中找到的參考資料：\n甲\n---\n乙\n\n問題：什麼是積木？"
    assert result.outputs["out"] == expected


async def test_unreachable_ollama_fails_the_block_with_its_message():
    message = "無法連線到 Ollama（http://x），請確認 Ollama 正在執行"
    chat = FakeChat(OllamaUnavailable(message))
    [segment] = plan_flow(spec_of(text_spec()), context(chat))
    events = Events()
    result = await run_segment(segment, "你好", events)
    assert (result.failed_block, result.error) == ("ag", message)
    assert events.pairs()[-1] == ("ag", "failed")


async def test_unexpected_error_is_explained():
    chat = FakeChat(httpx.ReadError("斷線"))
    [segment] = plan_flow(spec_of(text_spec()), context(chat))
    result = await run_segment(segment, "你好", Events())
    assert result.error == "這一步執行失敗：斷線。請檢查積木設定與輸入後重試。"


async def test_gate_handoff_takes_the_upstream_port_value():
    spec = spec_of({
        "blocks": [block("in", "input", kind="text"),
                   block("c", "condition", mode="contains", value="合約"),
                   block("ap", "approval"), block("o1", "output"), block("o2", "output")],
        "links": [link("in", "c"), link("c", "ap", source_port="false"), link("ap", "o1"),
                  link("c", "o2", source_port="true")],
    })
    segments = plan_flow(spec, context())
    taken = await run_segment(segments[0], "一般信件", Events())
    assert taken.handoffs == {"ap": "一般信件"} and taken.outputs == {}
    skipped = await run_segment(segments[0], "合約草稿", Events())
    assert skipped.handoffs == {} and skipped.outputs == {"o2": "合約草稿"}


async def test_phase2_template_specs_run_on_the_engine():
    fixtures = Path(__file__).resolve().parents[1] / "fixtures"
    for path in [*sorted(TEMPLATES.glob("*.json")), fixtures / "phase2-research-assistant.json"]:
        raw = json.loads(path.read_text(encoding="utf-8"))["spec"]
        for b in raw["blocks"]:
            if b["type"] == "knowledge":
                b["settings"]["knowledge_base_id"] = "kb"
        segments = plan_flow(spec_of(raw), context(FakeChat("90", "90", "90", "90")))
        assert segments, path.name
        for segment in segments:
            if not segment.block_ids:
                continue
            result = await run_segment(segment, "/data/範例.pdf", Events())
            assert result.failed_block is None, (path.name, result.error)
