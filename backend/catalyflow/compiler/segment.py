from collections import defaultdict
from dataclasses import dataclass

from catalyflow.flowspec.model import BlockType, FlowSpec

CUT_AFTER = {BlockType.DOC_PARSE}
CUT_AROUND = {BlockType.APPROVAL, BlockType.SAFETY}


@dataclass
class Segment:
    index: int
    block_ids: list[str]
    entry_block: str | None
    boundary_after: str | None


def topological_order(spec: FlowSpec) -> list[str]:
    indegree = {b.id: 0 for b in spec.blocks}
    children: dict[str, list[str]] = defaultdict(list)
    for link in spec.links:
        children[link.source].append(link.target)
        indegree[link.target] += 1
    ready = [b.id for b in spec.blocks if indegree[b.id] == 0]
    order: list[str] = []
    while ready:
        current = ready.pop(0)
        order.append(current)
        for child in children[current]:
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
    return order


def split_segments(spec: FlowSpec) -> list[Segment]:
    """在文件解析之後、人工審核與安全檢查前後切段。

    驗證已保證切段點位於單一路徑上，因此依拓撲順序遇到切段點就結束目前這一段。
    工具積木跟著它所連接的 Agent 放在同一段。
    """
    types = {b.id: b.type for b in spec.blocks}
    tool_owner = {
        link.source: link.target for link in spec.links if types[link.source] == BlockType.TOOL
    }
    order = [bid for bid in topological_order(spec) if types[bid] != BlockType.TOOL]

    segments: list[Segment] = []
    current: list[str] = []
    entry: str | None = None
    for bid in order:
        if types[bid] in CUT_AROUND:
            segments.append(Segment(len(segments), current, entry, bid))
            current, entry = [], bid
            continue
        current.append(bid)
        if types[bid] in CUT_AFTER:
            segments.append(Segment(len(segments), current, entry, bid))
            current, entry = [], bid
    if current:
        segments.append(Segment(len(segments), current, entry, None))

    for segment in segments:
        owned = [tool for tool, agent in tool_owner.items() if agent in segment.block_ids]
        segment.block_ids.extend(sorted(owned))
    return segments
