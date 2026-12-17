"""把流程切成段落樹：文件解析之後切段，人工審核與安全檢查前後切段。"""

from collections import defaultdict
from dataclasses import dataclass, field

from catalyflow.engine.context import EngineContext
from catalyflow.flowspec.model import BlockType, FlowSpec, ValidationIssue
from catalyflow.flowspec.validate import validate_flow

CUT_AFTER = {BlockType.DOC_PARSE}
GATES = {BlockType.APPROVAL, BlockType.SAFETY}


class FlowInvalid(Exception):
    def __init__(self, issues: list[ValidationIssue]):
        super().__init__("；".join(i.message for i in issues))
        self.issues = issues


@dataclass
class Segment:
    index: int
    block_ids: list[str]
    entry_block: str | None  # 這一段的輸入來自哪個切段點；None 表示從流程的起點開始
    parent: int | None  # 產生這一段輸入的段落
    exits: list[str]  # 這一段負責產生輸入的切段點


@dataclass
class PlannedSegment:
    index: int
    block_ids: list[str]
    entry_block: str | None
    parent: int | None
    exits: list[str]
    passthrough: list[str]  # 輸入原樣交給這些切段點（段落裡沒有積木在它們前面）
    output_blocks: list[str]
    spec: FlowSpec
    ctx: EngineContext
    # 每個 Agent 在這一段已用掉的呼叫序號；下屬被找好幾次時序號接著編，紀錄才不會互相覆蓋
    call_seq: dict[str, int] = field(default_factory=dict)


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


def attached_blocks(spec: FlowSpec) -> set[str]:
    """接到別人「工具」埠的積木：工具、下屬 Agent、當工具用的知識庫。它們由呼叫者執行。"""
    return {link.source for link in spec.links if link.target_port == "tools"}


def split_segments(spec: FlowSpec) -> list[Segment]:
    """依切段點把流程切成段落樹。

    每個輸入只能接一條連線，去掉工具連線後流程是一棵樹，所以每塊積木都有唯一的「最近切段點祖先」：
    文件解析在它之後切段，人工審核與安全檢查在它前後切段（閘道本身不屬於任何一段）。
    當作工具的積木放入每個（遞迴往上）呼叫它的主線 Agent 所在的段落。
    """
    types = {b.id: b.type for b in spec.blocks}
    attached = attached_blocks(spec)
    parent_of: dict[str, str] = {}
    tool_targets: dict[str, set[str]] = defaultdict(set)
    for link in spec.links:
        if link.source in attached:
            tool_targets[link.source].add(link.target)
        else:
            parent_of[link.target] = link.source
    order = [bid for bid in topological_order(spec) if bid not in attached]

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
        added: list[str] = []
        while True:  # 下屬的工具、下屬的下屬也要放進來
            more = sorted(
                tool for tool, targets in tool_targets.items()
                if tool not in members and not targets.isdisjoint(members)
            )
            if not more:
                break
            members.update(more)
            added += more
        segment.block_ids.extend(added)
    return segments


def plan_flow(spec: FlowSpec, ctx: EngineContext | None = None) -> list[PlannedSegment]:
    issues = validate_flow(spec)
    if issues:
        raise FlowInvalid(issues)
    context = ctx or EngineContext()
    types = {b.id: b.type for b in spec.blocks}
    attached = attached_blocks(spec)
    upstream = {link.target: link for link in spec.links if link.source not in attached}
    planned = []
    for seg in split_segments(spec):
        passthrough = [
            b for b in seg.exits if b in upstream and upstream[b].source == seg.entry_block
        ]
        planned.append(PlannedSegment(
            index=seg.index,
            block_ids=list(seg.block_ids),
            entry_block=seg.entry_block,
            parent=seg.parent,
            exits=list(seg.exits),
            passthrough=passthrough,
            output_blocks=[b for b in seg.block_ids if types[b] == BlockType.OUTPUT],
            spec=spec,
            ctx=context,
        ))
    return planned
