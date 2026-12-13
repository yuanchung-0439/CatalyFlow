import re
from dataclasses import dataclass, field
from typing import Any

from catalyflow.compiler.catalog import LANGFLOW_VERSION
from catalyflow.compiler.expand import (
    CompileContext,
    Expansion,
    connect,
    expand_block,
    make_edge,
    make_node,
)
from catalyflow.compiler.segment import Segment, split_segments
from catalyflow.flowspec.model import BlockType, FlowSpec, ValidationIssue
from catalyflow.flowspec.validate import validate_flow

SYNTHETIC_NODE = re.compile(r"^seg\d+__(input|handoff__.+)$")
HANDOFF_MARK = "__handoff__"


class CompileError(Exception):
    def __init__(self, issues: list[ValidationIssue]):
        super().__init__("；".join(i.message for i in issues))
        self.issues = issues


@dataclass
class CompiledSegment:
    index: int
    flow: dict[str, Any] | None  # 沒有任何積木的段落為 None：輸入原樣交給 passthrough 的切段點
    output_blocks: list[str]
    block_ids: list[str] = field(default_factory=list)
    entry_block: str | None = None
    parent: int | None = None
    exits: list[str] = field(default_factory=list)
    passthrough: list[str] = field(default_factory=list)


@dataclass
class CompiledFlow:
    segments: list[CompiledSegment]
    langflow_version: str = LANGFLOW_VERSION


def compile_flow(spec: FlowSpec, ctx: CompileContext) -> CompiledFlow:
    issues = validate_flow(spec)
    if issues:
        raise CompileError(issues)
    blocks = {b.id: b for b in spec.blocks}
    expansions = {b.id: expand_block(b, ctx) for b in spec.blocks if _expandable(b.type)}
    segments = [_compile_segment(seg, spec, blocks, expansions) for seg in split_segments(spec)]
    return CompiledFlow(segments=segments)


def _expandable(block_type: BlockType) -> bool:
    return block_type not in {BlockType.APPROVAL, BlockType.SAFETY}


def _compile_segment(
    seg: Segment, spec: FlowSpec, blocks: dict, expansions: dict[str, Expansion]
) -> CompiledSegment:
    members = set(seg.block_ids)
    upstream = {
        link.target: link for link in spec.links if blocks[link.source].type != BlockType.TOOL
    }
    passthrough = [
        b for b in seg.exits if b in upstream and upstream[b].source == seg.entry_block
    ]
    compiled = CompiledSegment(
        index=seg.index,
        flow=None,
        output_blocks=[bid for bid in seg.block_ids if blocks[bid].type == BlockType.OUTPUT],
        block_ids=list(seg.block_ids),
        entry_block=seg.entry_block,
        parent=seg.parent,
        exits=list(seg.exits),
        passthrough=passthrough,
    )
    if not members:
        return compiled

    nodes = [n for bid in seg.block_ids for n in expansions[bid].nodes]
    edges = [e for bid in seg.block_ids for e in expansions[bid].edges]
    for link in spec.links:
        if link.source in members and link.target in members:
            edges += connect(
                expansions[link.source], link.source_port, expansions[link.target], link.target_port
            )

    if seg.entry_block is not None:
        source = make_node(f"seg{seg.index}__input", "ChatInput", {"x": -400, "y": 0})
        nodes.append(source)
        entry = Expansion([source], [], {}, {"out": (source["id"], "message")})
        for link in spec.links:
            if link.source == seg.entry_block and link.target in members:
                edges += connect(entry, "out", expansions[link.target], link.target_port)

    for boundary in seg.exits:
        if boundary in passthrough:
            continue
        if boundary in members:  # 文件解析：交出它自己的輸出
            node_id, output = expansions[boundary].exits["out"]
        else:  # 閘道：交出上游積木接到閘道的那個輸出口
            link = upstream[boundary]
            node_id, output = expansions[link.source].exits[link.source_port]
        handoff_id = f"seg{seg.index}{HANDOFF_MARK}{boundary}"
        handoff = make_node(handoff_id, "ChatOutput", {"x": 1600, "y": 0})
        nodes.append(handoff)
        source_node = next(n for n in nodes if n["id"] == node_id)
        edges.append(make_edge(source_node, output, handoff, "input_value"))

    compiled.flow = {
        "name": f"CatalyFlow segment {seg.index + 1}",
        "data": {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 1}},
    }
    return compiled


def flow_stats(spec: FlowSpec, compiled: CompiledFlow) -> dict[str, int]:
    """同一個流程在 Langflow 裡要幾個元件、幾條連線（不含 CatalyFlow 切段用的接手節點）。

    跨段的連線在 Langflow 裡是一條直接的線：只計 seg 輸入節點連出的那一段，不計連進 handoff 的。
    """
    components = links = 0
    for segment in compiled.segments:
        if segment.flow is None:
            continue
        data = segment.flow["data"]
        components += sum(1 for n in data["nodes"] if not SYNTHETIC_NODE.match(n["id"]))
        links += sum(1 for e in data["edges"] if not SYNTHETIC_NODE.match(e["target"]))
    return {
        "blocks": len(spec.blocks),
        "components": components,
        "links": links,
        "segments": len(compiled.segments),
    }
