import importlib.util
import json
import re
from pathlib import Path

import pytest
from lfx.load.load import load_flow_from_json

from catalyflow.compiler.expand import CompileContext, Expansion, block_id_of, connect, expand_block
from catalyflow.compiler.handles import encode_handle
from catalyflow.flowspec.model import Block

FIXTURES = Path(__file__).parent.parent / "fixtures"
CTX = CompileContext(
    ollama_url="http://ollama.test:11434",
    knowledge_bases={"kb1": "kb_kb1"},
    database_url_for_vectors="postgresql://u:p@db.test:5432/catalyflow",
)


def blk(bid, btype, **settings):
    return Block(id=bid, type=btype, settings=settings)


def as_flow(*expansions: Expansion, edges=()):
    nodes = [n for e in expansions for n in e.nodes]
    all_edges = [x for e in expansions for x in e.edges] + list(edges)
    return {"data": {"nodes": nodes, "edges": all_edges}, "name": "test"}


def wrap(block: Block) -> dict:
    """把單一積木包在輸入與輸出之間，組成可載入的完整流程。"""
    source = expand_block(blk("src", "input", kind="text"), CTX)
    sink = expand_block(blk("sink", "output"), CTX)
    target = expand_block(block, CTX)
    edges = []
    if "in" in target.entries:
        edges += connect(source, "out", target, "in")
    for port in target.exits:
        edges += connect(target, port, sink, "in")
    return as_flow(source, target, sink, edges=edges)


def test_encode_handle_matches_langflow():
    edge = json.loads((FIXTURES / "langflow_edge.json").read_text())
    assert encode_handle(edge["data"]["sourceHandle"]) == edge["sourceHandle"]
    assert encode_handle(edge["data"]["targetHandle"]) == edge["targetHandle"]


PHASE1_BLOCKS = [
    blk("b", "doc_parse"),
    blk("b", "agent", instructions="請摘要", model="breeze2:8b"),
    blk("b", "knowledge", knowledge_base_id="kb1"),
    blk("b", "condition", mode="contains", value="合約"),
    blk("b", "condition", mode="llm_judge", value="內容是否為合約"),
]


@pytest.mark.parametrize(
    "block", PHASE1_BLOCKS, ids=lambda b: f"{b.type}-{b.settings.get('mode', '')}"
)
def test_phase1_block_expands_and_loads(block):
    load_flow_from_json(wrap(block))


def test_input_and_output_load():
    source = expand_block(blk("src", "input", kind="file"), CTX)
    sink = expand_block(blk("sink", "output"), CTX)
    load_flow_from_json(as_flow(source, sink, edges=connect(source, "out", sink, "in")))


@pytest.mark.parametrize("tool_kind", ["calculator", "url_reader"])
def test_tool_attaches_to_agent_and_loads(tool_kind):
    agent = expand_block(blk("ag", "agent", instructions="x", model="qwen3:4b-instruct"), CTX)
    tool = expand_block(blk("t", "tool", tool_kind=tool_kind), CTX)
    source = expand_block(blk("src", "input", kind="text"), CTX)
    sink = expand_block(blk("sink", "output"), CTX)
    edges = (
        connect(source, "out", agent, "in")
        + connect(tool, "out", agent, "tools")
        + connect(agent, "out", sink, "in")
    )
    load_flow_from_json(as_flow(source, tool, agent, sink, edges=edges))


def node_by_suffix(expansion, suffix):
    return next(n for n in expansion.nodes if n["id"].endswith(suffix))


def test_agent_settings_applied():
    exp = expand_block(blk("b3", "agent", instructions="你是分類助理", model="breeze2:8b"), CTX)
    agent = node_by_suffix(exp, "__agent")["data"]["node"]["template"]
    model = node_by_suffix(exp, "__model")["data"]["node"]["template"]
    assert agent["system_prompt"]["value"] == "你是分類助理"
    assert model["model_name"]["value"] == "breeze2:8b"
    assert model["base_url"]["value"] == CTX.ollama_url


@pytest.mark.parametrize(("ocr", "engine"), [(False, "None"), (True, "rapidocr")])
def test_doc_parse_ocr_uses_an_installed_engine(ocr, engine):
    exp = expand_block(blk("dp", "doc_parse", ocr=ocr), CTX)
    docling = node_by_suffix(exp, "__docling")["data"]["node"]["template"]
    assert docling["ocr_engine"]["value"] == engine
    if ocr:
        assert importlib.util.find_spec(engine) is not None


@pytest.mark.parametrize(
    ("answer", "taken"),
    [
        ("是", True), ("是的，符合。", True), ("「是」", True),
        ("否，這不是合約", False), ("不是", False), ("否", False),
    ],
)
def test_llm_judge_routes_only_on_a_yes_answer(answer, taken):
    exp = expand_block(blk("c", "condition", mode="llm_judge", value="這是合約"), CTX)
    router = node_by_suffix(exp, "__router")["data"]["node"]["template"]
    assert router["operator"]["value"] == "regex"
    # lfx 的路由器以 re.match 比對模型的回答
    assert bool(re.match(router["match_text"]["value"], answer)) is taken


@pytest.mark.parametrize(
    ("text", "taken"), [("這是一份合約", True), ("合約書", True), ("報告", False)]
)
def test_regex_condition_matches_anywhere_in_text(text, taken):
    exp = expand_block(blk("c", "condition", mode="regex", value="合約"), CTX)
    router = node_by_suffix(exp, "__router")["data"]["node"]["template"]
    assert bool(re.match(router["match_text"]["value"], text)) is taken


def test_knowledge_uses_collection_and_disables_variable_lookup():
    exp = expand_block(blk("k", "knowledge", knowledge_base_id="kb1"), CTX)
    store = node_by_suffix(exp, "__store")["data"]["node"]["template"]
    assert store["collection_name"]["value"] == "kb_kb1"
    assert store["pg_server_url"]["value"] == CTX.database_url_for_vectors
    assert store["pg_server_url"]["load_from_db"] is False


def test_node_ids_deterministic():
    block = blk("b9", "agent", instructions="x", model="m")
    first = [n["id"] for n in expand_block(block, CTX).nodes]
    second = [n["id"] for n in expand_block(block, CTX).nodes]
    assert first == second
    assert all(block_id_of(i) == "b9" for i in first)


def test_schedule_block_expands_like_input():
    block = blk("in", "schedule", cron="0 9 * * *", kind="text", text="今日摘要")
    expansion = expand_block(block, CTX)
    assert [n["data"]["type"] for n in expansion.nodes] == ["ChatInput"]
    assert expansion.exits == {"out": ("in__chat", "message")}
