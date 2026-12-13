from collections import defaultdict
from dataclasses import dataclass

from catalyflow.flowspec.model import BlockType, FlowSpec

CUT_AFTER = {BlockType.DOC_PARSE}
GATES = {BlockType.APPROVAL, BlockType.SAFETY}


@dataclass
class Segment:
    index: int
    block_ids: list[str]
    entry_block: str | None  # 這一段的輸入來自哪個切段點；None 表示從流程的起點開始
    parent: int | None  # 產生這一段輸入的段落
    exits: list[str]  # 這一段負責產生輸入的切段點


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
    """依切段點把流程切成段落樹。

    每個輸入只能接一條連線，去掉工具連線後流程是一棵樹，所以每塊積木都有唯一的「最近切段點祖先」：
    文件解析在它之後切段，人工審核與安全檢查在它前後切段（閘道本身不屬於任何一段）。
    工具積木放入每個有連到它的 Agent 所在的段落。
    """
    types = {b.id: b.type for b in spec.blocks}
    parent_of: dict[str, str] = {}
    tool_targets: dict[str, set[str]] = defaultdict(set)
    for link in spec.links:
        if types[link.source] == BlockType.TOOL:
            tool_targets[link.source].add(link.target)
        else:
            parent_of[link.target] = link.source
    order = [bid for bid in topological_order(spec) if types[bid] != BlockType.TOOL]

    def owner(block_id: str) -> str | None:
        """往上找最近的切段點；這塊積木屬於該切段點開始的那一段。"""
        current = parent_of.get(block_id)
        while current is not None:
            if types[current] in CUT_AFTER or types[current] in GATES:
                return current
            current = parent_of.get(current)
        return None

    boundaries = [bid for bid in order if types[bid] in CUT_AFTER or types[bid] in GATES]
    index_of: dict[str | None, int] = {None: 0}
    for position, boundary in enumerate(boundaries, start=1):
        index_of[boundary] = position
    segments = [Segment(0, [], None, None, [])]
    segments += [Segment(index_of[b], [], b, None, []) for b in boundaries]

    for bid in order:
        if types[bid] not in GATES:
            segments[index_of[owner(bid)]].block_ids.append(bid)

    for boundary in boundaries:
        if types[boundary] in CUT_AFTER:
            producer = index_of[owner(boundary)]
        else:
            upstream = parent_of[boundary]
            is_boundary = types[upstream] in CUT_AFTER or types[upstream] in GATES
            producer = index_of[upstream] if is_boundary else index_of[owner(upstream)]
        segments[index_of[boundary]].parent = producer
        segments[producer].exits.append(boundary)

    for segment in segments:
        members = set(segment.block_ids)
        segment.block_ids.extend(sorted(
            tool for tool, targets in tool_targets.items() if not targets.isdisjoint(members)
        ))
    return segments
