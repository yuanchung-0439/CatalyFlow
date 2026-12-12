import httpx
import pytest

from catalyflow.compiler.compile import CompiledSegment, compile_flow
from catalyflow.compiler.expand import CompileContext
from catalyflow.flowspec.model import Block, FlowSpec, Link
from catalyflow.runner.events import StepStatus
from catalyflow.runner.segment_runner import humanize_error, run_segment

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


def test_humanize_connection_refused():
    message = humanize_error(httpx.ConnectError("[Errno 61] Connection refused"), "b2")
    assert "無法連線到 Ollama" in message


def test_humanize_model_missing():
    error = RuntimeError('model "qwen3:4b-instruct" not found, try pulling it')
    message = humanize_error(error, "b")
    assert message == "模型 qwen3:4b-instruct 尚未下載，請執行 ollama pull qwen3:4b-instruct"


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
