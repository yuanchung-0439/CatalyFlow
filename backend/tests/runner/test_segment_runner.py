import asyncio
import json

import httpx
import pytest
from lfx.events import event_manager
from lfx.run import base

from catalyflow.compiler.compile import CompiledSegment, compile_flow
from catalyflow.compiler.expand import CompileContext
from catalyflow.flowspec.model import Block, FlowSpec, Link
from catalyflow.runner.events import StepStatus
from catalyflow.runner.segment_runner import enable_ssrf_protection, humanize_error, run_segment

CTX = CompileContext(ollama_url="http://localhost:11434")


def ln(source, target, source_port="out", target_port="in"):
    return Link(source=source, source_port=source_port, target=target, target_port=target_port)


def fake_segment(node_ids, output_blocks=()):
    nodes = [{"id": n, "data": {"type": "X"}} for n in node_ids]
    return CompiledSegment(index=0, flow={"data": {"nodes": nodes, "edges": []}},
                           output_blocks=list(output_blocks))


def end(node_id, text=None):
    data = {"results": {"message": {"data": {"text": text}}}} if text is not None else {}
    return ("end_vertex", {"build_data": {"id": node_id, "valid": True, "data": data}})


async def collect(segment, script=None, error=None, input_value="hi"):
    events = []

    async def execute(flow, value, emit):
        for name, payload in script or []:
            await emit(name, payload)
        if error:
            raise error

    async def on_event(event):
        events.append(event)

    result = await run_segment(segment, input_value, on_event, execute=execute)
    return events, result


async def test_events_are_reported_per_block():
    seg = fake_segment(["b1__chat", "b2__model", "b2__agent"])
    script = [("build_start", {"id": "b1__chat"}), end("b1__chat"),
              ("build_start", {"id": "b2__model"}), end("b2__model"),
              ("build_start", {"id": "b2__agent"}), end("b2__agent")]
    events, result = await collect(seg, script)
    assert [(e.block_id, e.status) for e in events] == [
        ("b1", StepStatus.RUNNING), ("b1", StepStatus.DONE),
        ("b2", StepStatus.RUNNING), ("b2", StepStatus.DONE),
    ]
    assert result.failed_block is None


async def test_node_error_marks_block_failed_with_readable_message():
    seg = fake_segment(["b1__chat", "b2__model", "b2__agent"])
    script = [("build_start", {"id": "b1__chat"}), end("b1__chat"),
              ("build_start", {"id": "b2__model"})]
    error = RuntimeError('Error building Component Ollama: model "breeze2:8b" not found')
    events, result = await collect(seg, script, error=error)
    assert events[-1].block_id == "b2" and events[-1].status == StepStatus.FAILED
    assert result.failed_block == "b2"
    assert "breeze2:8b" in result.error and "ollama pull" in result.error


async def test_emit_failure_accounts_for_every_queued_event(monkeypatch):
    segment = fake_segment(["b__chat"])
    queues = []

    def capture_queue(queue):
        queues.append(queue)
        return queue

    async def run_flow(event_manager, **kwargs):
        for name, data in [("build_start", {"id": "b__chat"}), end("b__chat")]:
            message = json.dumps({"event": name, "data": data}).encode()
            event_manager.put_nowait((None, message, 0))

    async def broken(event):
        raise RuntimeError("無法儲存積木狀態")

    monkeypatch.setattr(event_manager, "create_default_event_manager", capture_queue)
    monkeypatch.setattr(base, "run_flow", run_flow)
    result = await asyncio.wait_for(run_segment(segment, "測試", broken), timeout=1)
    assert result.failed_block == "b" and "儲存" in result.error
    await asyncio.wait_for(queues[0].join(), timeout=1)


def test_humanize_connection_refused():
    message = humanize_error(httpx.ConnectError("[Errno 61] Connection refused"), "b2")
    assert "無法連線到 Ollama" in message


def test_humanize_model_missing():
    error = RuntimeError('model "qwen3:4b-instruct" not found, try pulling it')
    message = humanize_error(error, "b")
    assert message == "模型 qwen3:4b-instruct 尚未下載，請執行 ollama pull qwen3:4b-instruct"


@pytest.mark.parametrize("source", ["original_exception", "cause"])
def test_humanize_run_error_uses_wrapped_exception(source):
    cause = httpx.ConnectError("Connection refused")
    if source == "original_exception":
        error = base.RunError("Failed to execute graph", cause)
    else:
        error = base.RunError("Failed to execute graph")
        error.__cause__ = cause
    assert "無法連線到 Ollama" in humanize_error(error, "ag")


def condition_spec():
    return FlowSpec(
        blocks=[Block(id="in", type="input", settings={"kind": "text"}),
                Block(id="c", type="condition", settings={"mode": "contains", "value": "合約"}),
                Block(id="o1", type="output"), Block(id="o2", type="output")],
        links=[ln("in", "c"), ln("c", "o1", "true"), ln("c", "o2", "false")],
    )


async def run_real(spec, text):
    segment = compile_flow(spec, CTX).segments[0]
    events = []

    async def on_event(event):
        events.append(event)

    return await run_segment(segment, text, on_event), events


async def test_condition_routes_original_text():
    result, _ = await run_real(condition_spec(), "這是一份合約")
    assert result.outputs == {"o1": "這是一份合約"}


async def test_long_chinese_text_is_not_truncated():
    text = "長篇中文內容測試。" * 6000 + "合約"
    result, _ = await run_real(condition_spec(), text)
    assert len(result.outputs["o1"]) == len(text)


@pytest.mark.ollama
async def test_real_run_agent():
    spec = FlowSpec(
        blocks=[Block(id="in", type="input", settings={"kind": "text"}),
                Block(id="ag", type="agent",
                      settings={"instructions": "只回答一個詞。", "model": "qwen3:4b-instruct"}),
                Block(id="out", type="output")],
        links=[ln("in", "ag"), ln("ag", "out")],
    )
    result, events = await run_real(spec, "台灣的首都是哪裡？")
    assert result.failed_block is None
    assert result.outputs["out"].strip()
    assert ("ag", StepStatus.DONE) in [(e.block_id, e.status) for e in events]


def test_humanize_unknown_error_keeps_first_line_of_reason():
    error = ValueError("context length 8192 exceeded\ntraceback details")
    message = humanize_error(error, "ag")
    assert "context length 8192 exceeded" in message
    assert "traceback details" not in message
    assert "請檢查積木設定與輸入後重試" in message


async def test_step_output_comes_from_component_outputs():
    # lfx 只在對話節點的 results 放訊息；其他節點的文字在 outputs 裡（實際事件的形狀）
    seg = fake_segment(["ag__model", "ag__agent", "dp__export", "dp__text"])

    def done(node_id, outputs):
        return ("end_vertex", {"build_data": {"id": node_id, "valid": True,
                                              "data": {"results": {}, "outputs": outputs}}})

    script = [
        ("build_start", {"id": "ag__model"}), done("ag__model", {}),
        ("build_start", {"id": "ag__agent"}),
        done("ag__agent", {"response": {"message": "玉山", "type": "text"}}),
        ("build_start", {"id": "dp__export"}),
        done("dp__export", {"data": {"message": "", "type": "unknown"},
                            "dataframe": {"message": [{"text": "x"}], "type": "array"}}),
        ("build_start", {"id": "dp__text"}),
        done("dp__text", {"parsed_text": {"message": "解析後的全文", "type": "text"}}),
    ]
    events, _ = await collect(seg, script)
    outputs = {e.block_id: e.output for e in events if e.status == StepStatus.DONE}
    assert outputs == {"ag": "玉山", "dp": "解析後的全文"}


def test_url_tool_cannot_reach_private_addresses():
    from lfx.utils.ssrf_protection import SSRFProtectionError, validate_url_for_ssrf

    enable_ssrf_protection()
    private = ("http://127.0.0.1:5432/", "http://169.254.169.254/latest/meta-data/", "http://10.0.0.1/")
    for url in private:
        with pytest.raises(SSRFProtectionError):
            validate_url_for_ssrf(url, warn_only=False)


async def test_handoff_nodes_report_text_per_boundary():
    seg = fake_segment(["a__agent", "seg0__handoff__ap"])
    script = [("build_start", {"id": "a__agent"}), end("a__agent", "答案"),
              end("seg0__handoff__ap", "答案")]
    _, result = await collect(seg, script)
    assert result.handoffs == {"ap": "答案"}
