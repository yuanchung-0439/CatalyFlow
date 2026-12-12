import re
from dataclasses import dataclass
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

SYNTHETIC_NODE = re.compile(r"^seg\d+__(input|handoff)$")


class CompileError(Exception):
    def __init__(self, issues: list[ValidationIssue]):
        super().__init__("；".join(i.message for i in issues))
        self.issues = issues


@dataclass
class CompiledSegment:
    index: int
    flow: dict[str, Any]
    output_blocks: list[str]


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
    return block_type not in {BlockType.APPROVAL, BlockType.SAFETY, BlockType.SCHEDULE}


def _compile_segment(
    seg: Segment, spec: FlowSpec, blocks: dict, expansions: dict[str, Expansion]
) -> CompiledSegment:
    members = set(seg.block_ids)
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

    if seg.boundary_after is not None and seg.boundary_after in members:
        handoff = make_node(f"seg{seg.index}__handoff", "ChatOutput", {"x": 1600, "y": 0})
        nodes.append(handoff)
        node_id, output = expansions[seg.boundary_after].exits["out"]
        source_node = next(n for n in nodes if n["id"] == node_id)
        edges.append(make_edge(source_node, output, handoff, "input_value"))

    outputs = [bid for bid in seg.block_ids if blocks[bid].type == BlockType.OUTPUT]
    flow = {
        "name": f"CatalyFlow segment {seg.index + 1}",
        "data": {"nodes": nodes, "edges": edges, "viewport": {"x": 0, "y": 0, "zoom": 1}},
    }
    return CompiledSegment(index=seg.index, flow=flow, output_blocks=outputs)


def flow_stats(spec: FlowSpec, compiled: CompiledFlow) -> dict[str, int]:
    """同一個流程在 Langflow 裡要幾個元件、幾條連線（不含 CatalyFlow 切段用的接手節點）。

    跨段的連線在 Langflow 裡是一條直接的線：只計 seg 輸入節點連出的那一段，不計連進 handoff 的。
    """
    components = links = 0
    for segment in compiled.segments:
        data = segment.flow["data"]
        components += sum(1 for n in data["nodes"] if not SYNTHETIC_NODE.match(n["id"]))
        links += sum(1 for e in data["edges"] if not SYNTHETIC_NODE.match(e["target"]))
    return {
        "blocks": len(spec.blocks),
        "components": components,
        "links": links,
        "segments": len(compiled.segments),
    }
