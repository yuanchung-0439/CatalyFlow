import json

import pytest
from lfx.load.load import load_flow_from_json

from catalyflow.compiler.compile import CompileError, compile_flow
from catalyflow.compiler.expand import CompileContext
from catalyflow.compiler.segment import split_segments
from catalyflow.flowspec.model import Block, FlowSpec, Link

CTX = CompileContext(ollama_url="http://ollama.test:11434")


def blk(bid, btype, **settings):
    return Block(id=bid, type=btype, settings=settings)


def ln(source, target, source_port="out", target_port="in"):
    return Link(source=source, source_port=source_port, target=target, target_port=target_port)


def simple():
    return FlowSpec(
        blocks=[
            blk("in", "input", kind="text"),
            blk("ag", "agent", instructions="x", model="m"),
            blk("out", "output"),
        ],
        links=[ln("in", "ag"), ln("ag", "out")],
    )


def doc_flow(fan_out=False):
    blocks = [
        blk("in", "input", kind="file"),
        blk("dp", "doc_parse"),
        blk("a", "agent", instructions="x", model="m"),
        blk("o1", "output"),
    ]
    links = [ln("in", "dp"), ln("dp", "a"), ln("a", "o1")]
    if fan_out:
        blocks += [blk("b", "agent", instructions="y", model="m"), blk("o2", "output")]
        links += [ln("dp", "b"), ln("b", "o2")]
    return FlowSpec(blocks=blocks, links=links)


def node_ids(segment):
    return {n["id"] for n in segment.flow["data"]["nodes"]}


def edge_pairs(segment):
    return {(e["source"], e["target"]) for e in segment.flow["data"]["edges"]}


def test_no_boundary_single_segment():
    segments = split_segments(simple())
    assert len(segments) == 1
    assert set(segments[0].block_ids) == {"in", "ag", "out"}


def test_doc_parse_splits_into_two_segments():
    compiled = compile_flow(doc_flow(), CTX)
    assert len(compiled.segments) == 2
    first, second = compiled.segments
    assert "seg0__handoff__dp" in node_ids(first)
    assert ("dp__text", "seg0__handoff__dp") in edge_pairs(first)
    assert "seg1__input" in node_ids(second)
    assert ("seg1__input", "a__agent") in edge_pairs(second)
    assert second.output_blocks == ["o1"]


def test_doc_parse_keeps_uploaded_file():
    first = compile_flow(doc_flow(), CTX).segments[0]
    docling = next(n for n in first.flow["data"]["nodes"] if n["data"]["type"] == "DoclingInline")
    template = docling["data"]["node"]["template"]
    assert template["delete_server_file_after_processing"]["value"] is False


def test_fan_out_after_doc_parse_feeds_both_agents():
    second = compile_flow(doc_flow(fan_out=True), CTX).segments[1]
    assert {("seg1__input", "a__agent"), ("seg1__input", "b__agent")} <= edge_pairs(second)
    assert sorted(second.output_blocks) == ["o1", "o2"]


def test_every_segment_loads():
    for segment in compile_flow(doc_flow(fan_out=True), CTX).segments:
        load_flow_from_json(segment.flow)


def test_invalid_spec_raises_compile_error():
    spec = simple()
    spec.blocks.pop()  # 移除輸出積木
    spec.links.pop()
    with pytest.raises(CompileError) as excinfo:
        compile_flow(spec, CTX)
    assert excinfo.value.issues


def test_compile_is_deterministic():
    first = compile_flow(doc_flow(fan_out=True), CTX)
    second = compile_flow(doc_flow(fan_out=True), CTX)
    dump = lambda c: json.dumps([s.flow for s in c.segments], sort_keys=True)  # noqa: E731
    assert dump(first) == dump(second)


def test_tool_follows_its_agent_segment():
    spec = doc_flow()
    spec.blocks.append(blk("t", "tool", tool_kind="calculator"))
    spec.links.append(ln("t", "a", target_port="tools"))
    first, second = compile_flow(spec, CTX).segments
    assert "t__tool" in node_ids(second) and "t__tool" not in node_ids(first)


def test_shared_calculator_connects_to_agents_on_both_sides_of_approval():
    spec = FlowSpec(
        blocks=[
            blk("in", "input", kind="text"),
            blk("before", "agent", instructions="計算總額", model="m"),
            blk("approval", "approval"),
            blk("after", "agent", instructions="核對總額", model="m"),
            blk("out", "output"),
            blk("calculator", "tool", tool_kind="calculator"),
        ],
        links=[
            ln("in", "before"), ln("before", "approval"),
            ln("approval", "after"), ln("after", "out"),
            ln("calculator", "before", target_port="tools"),
            ln("calculator", "after", target_port="tools"),
        ],
    )
    before, after = compile_flow(spec, CTX).segments
    for segment, agent in [(before, "before"), (after, "after")]:
        nodes = [node["id"] for node in segment.flow["data"]["nodes"]]
        assert nodes.count("calculator__tool") == 1
        assert ("calculator__tool", f"{agent}__agent") in edge_pairs(segment)


def test_agent_has_no_hidden_date_tool():
    agent = next(n for n in compile_flow(simple(), CTX).segments[0].flow["data"]["nodes"]
                 if n["data"]["type"] == "Agent")
    assert agent["data"]["node"]["template"]["add_current_date_tool"]["value"] is False


def branch_approval_flow():
    """parse 之後分兩路，只有 a1 那一路接人工審核。"""
    return FlowSpec(
        blocks=[
            blk("in", "input", kind="file"),
            blk("dp", "doc_parse"),
            blk("a1", "agent", instructions="x", model="m"),
            blk("ap", "approval"),
            blk("o1", "output"),
            blk("a2", "agent", instructions="y", model="m"),
            blk("o2", "output"),
        ],
        links=[ln("in", "dp"), ln("dp", "a1"), ln("a1", "ap"), ln("ap", "o1"),
               ln("dp", "a2"), ln("a2", "o2")],
    )


def shape(segments):
    return [(set(s.block_ids), s.entry_block, s.parent, s.exits) for s in segments]


def test_approval_on_a_branch_makes_a_segment_tree():
    assert shape(split_segments(branch_approval_flow())) == [
        ({"in", "dp"}, None, None, ["dp"]),
        ({"a1", "a2", "o2"}, "dp", 0, ["ap"]),
        ({"o1"}, "ap", 1, []),
    ]


def test_gate_handoff_comes_from_its_upstream_block():
    compiled = compile_flow(branch_approval_flow(), CTX)
    middle = compiled.segments[1]
    assert middle.exits == ["ap"] and middle.passthrough == []
    assert ("a1__agent", "seg1__handoff__ap") in edge_pairs(middle)
    last = compiled.segments[2]
    assert ("seg2__input", "o1__chat") in edge_pairs(last)
    assert last.output_blocks == ["o1"]


def test_gate_on_condition_false_port_takes_the_false_output():
    spec = FlowSpec(
        blocks=[blk("in", "input", kind="text"),
                blk("c", "condition", mode="contains", value="合約"),
                blk("ap", "approval"), blk("o1", "output"), blk("o2", "output")],
        links=[ln("in", "c"), ln("c", "ap", source_port="false"), ln("ap", "o1"),
               ln("c", "o2", source_port="true")],
    )
    first = compile_flow(spec, CTX).segments[0]
    edge = next(e for e in first.flow["data"]["edges"] if e["target"] == "seg0__handoff__ap")
    assert edge["source"].startswith("c__") and "false_result" in edge["sourceHandle"]


def test_gate_right_after_doc_parse_is_a_passthrough():
    spec = FlowSpec(
        blocks=[blk("in", "input", kind="file"), blk("dp", "doc_parse"), blk("sf", "safety"),
                blk("a", "agent", instructions="x", model="m"), blk("o", "output")],
        links=[ln("in", "dp"), ln("dp", "sf"), ln("sf", "a"), ln("a", "o")],
    )
    segments = compile_flow(spec, CTX).segments
    assert shape(segments) == [
        ({"in", "dp"}, None, None, ["dp"]),
        (set(), "dp", 0, ["sf"]),
        ({"a", "o"}, "sf", 1, []),
    ]
    assert segments[1].flow is None and segments[1].passthrough == ["sf"]


def test_gate_after_gate_is_a_passthrough():
    spec = FlowSpec(
        blocks=[blk("in", "input", kind="text"), blk("a", "agent", instructions="x", model="m"),
                blk("ap1", "approval"), blk("ap2", "approval"), blk("o", "output")],
        links=[ln("in", "a"), ln("a", "ap1"), ln("ap1", "ap2"), ln("ap2", "o")],
    )
    segments = compile_flow(spec, CTX).segments
    assert shape(segments) == [
        ({"in", "a"}, None, None, ["ap1"]),
        (set(), "ap1", 0, ["ap2"]),
        ({"o"}, "ap2", 1, []),
    ]
    assert segments[1].passthrough == ["ap2"]


def test_segment_tree_flows_load_and_are_deterministic():
    first = compile_flow(branch_approval_flow(), CTX)
    second = compile_flow(branch_approval_flow(), CTX)
    flows = [json.dumps([s.flow for s in c.segments]) for c in (first, second)]
    assert flows[0] == flows[1]
    for segment in first.segments:
        if segment.flow is not None:
            load_flow_from_json(segment.flow)

