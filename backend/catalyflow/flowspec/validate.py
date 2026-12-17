import re
from collections import Counter, defaultdict

from croniter import croniter

from catalyflow.flowspec.blocks import (
    BLOCKS,
    PORT_TYPE_LABELS,
    SETTING_LABELS,
    START_TYPES,
    output_port_type,
)
from catalyflow.flowspec.model import Block, BlockType, FlowSpec, ValidationIssue

RESERVED_SEGMENT_PREFIX = re.compile(r"^seg\d")
# 文件解析之後切段的位置在整個流程的入口附近，上游不能分岔；人工審核與安全檢查可以放在任何分支上
SINGLE_PATH_TYPES = {BlockType.DOC_PARSE}
SETTING_CHOICES = {
    BlockType.TOOL: ("tool_kind", ("calculator", "url_reader")),
    BlockType.CONDITION: ("mode", ("contains", "equals", "regex", "llm_judge")),
    BlockType.APPROVAL: ("mode", ("low_confidence", "always")),
    BlockType.SCHEDULE: ("kind", ("text", "file")),
}
# 積木 → 設定 → （最小值, 最大值）；值必須是整數
INT_RANGES = {
    BlockType.APPROVAL: {"threshold": (0, 100)},
    BlockType.SCHEDULE: {"retries": (0, 5), "retry_base_seconds": (10, 3600)},
}


def block_label(block: Block) -> str:
    return str(block.settings.get("label") or BLOCKS[block.type].label)


def validate_flow(
    spec: FlowSpec, known_knowledge_bases: set[str] | None = None
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    blocks = {b.id: b for b in spec.blocks}

    def add(block_id: str | None, code: str, message: str) -> None:
        issues.append(ValidationIssue(block_id=block_id, code=code, message=message))

    for block_id, count in Counter(b.id for b in spec.blocks).items():
        if count > 1:
            add(block_id, "duplicate_block_id", f"積木 ID「{block_id}」重複，請改名後再儲存。")
        if "__" in block_id or block_id == "handoff" or RESERVED_SEGMENT_PREFIX.match(block_id):
            add(
                block_id, "invalid_block_id", f"積木 ID「{block_id}」含有保留名稱，請改名後再儲存。"
            )

    starts = [b for b in spec.blocks if b.type in START_TYPES]
    if not starts:
        add(None, "missing_start", "流程需要一個起點：請加入「輸入」或「排程觸發」積木。")
    elif len(starts) > 1:
        add(None, "multiple_starts", "流程只能有一個起點，請保留一個「輸入」或「排程觸發」積木。")
    if not any(b.type == BlockType.OUTPUT for b in spec.blocks):
        add(None, "missing_output", "流程至少需要一個「輸出」積木。")

    for b in spec.blocks:
        definition = BLOCKS[b.type]
        required = list(definition.required_settings)
        if b.type == BlockType.SCHEDULE and b.settings.get("kind") == "text":
            required.append("text")
        for key in required:
            if b.settings.get(key) in (None, ""):
                label = SETTING_LABELS.get(key, key)
                add(b.id, "missing_setting", f"「{block_label(b)}」缺少必填設定：{label}。")
        choices = SETTING_CHOICES.get(b.type)
        if choices is not None:
            key, allowed = choices
            value = b.settings.get(key)
            if value not in (None, "") and value not in allowed:
                add(
                    b.id,
                    "invalid_setting",
                    f"「{block_label(b)}」的{SETTING_LABELS[key]}不正確，"
                    f"請選擇{'、'.join(allowed)}。",
                )
        for key, (low, high) in INT_RANGES.get(b.type, {}).items():
            value = b.settings.get(key)
            if key in b.settings and (type(value) is not int or not low <= value <= high):
                add(
                    b.id, "invalid_setting",
                    f"「{block_label(b)}」的{SETTING_LABELS[key]}必須是 {low} 到 {high} 的整數。",
                )
        cron = b.settings.get("cron")
        if b.type == BlockType.SCHEDULE and cron not in (None, ""):
            if not isinstance(cron, str) or not croniter.is_valid(cron):
                add(
                    b.id, "invalid_cron",
                    f"排程時間「{cron}」不是有效的 cron 格式，例如每天 9 點是 0 9 * * *。",
                )
        if b.type == BlockType.CONDITION and b.settings.get("mode") == "regex":
            try:
                re.compile(str(b.settings.get("value", "")))
            except re.error:
                add(
                    b.id, "invalid_setting",
                    f"「{block_label(b)}」的條件內容不是有效的正規表示式，請檢查括號與特殊字元。",
                )
        if b.type == BlockType.KNOWLEDGE and "top_k" in b.settings:
            top_k = b.settings["top_k"]
            if type(top_k) is not int or not 1 <= top_k <= 20:
                add(
                    b.id, "invalid_setting",
                    f"「{block_label(b)}」的檢索筆數（top_k）必須是 1 到 20 的整數。",
                )
        if b.type == BlockType.AGENT and "temperature" in b.settings:
            temperature = b.settings["temperature"]
            if type(temperature) not in (int, float) or not 0 <= temperature <= 2:
                add(
                    b.id, "invalid_setting",
                    f"「{block_label(b)}」的溫度（temperature）必須是 0 到 2 的數字。",
                )
        kb = b.settings.get("knowledge_base_id")
        if b.type == BlockType.KNOWLEDGE and kb not in (None, ""):
            if not isinstance(kb, str):
                add(
                    b.id,
                    "invalid_setting",
                    f"「{block_label(b)}」的知識庫設定格式不正確，請重新選擇知識庫。",
                )
            elif known_knowledge_bases is not None and kb not in known_knowledge_bases:
                add(
                    b.id,
                    "unknown_knowledge_base",
                    f"「{block_label(b)}」選擇的知識庫不存在，請重新選擇。",
                )

    valid_links = []
    for link in spec.links:
        source, target = blocks.get(link.source), blocks.get(link.target)
        if source is None or target is None:
            add(
                link.target if source else link.source,
                "unknown_block",
                "有一條連線指向不存在的積木，請刪除這條連線。",
            )
            continue
        src_type = output_port_type(source.type, link.source_port, source.settings)
        tgt_type = BLOCKS[target.type].inputs.get(link.target_port)
        if src_type is None or tgt_type is None:
            add(target.id, "unknown_port", f"「{block_label(target)}」的連接埠不存在。")
            continue
        if src_type != tgt_type:
            add(
                target.id,
                "port_type_mismatch",
                f"「{block_label(source)}」的輸出是{PORT_TYPE_LABELS[src_type]}，"
                f"無法接到「{block_label(target)}」的{PORT_TYPE_LABELS[tgt_type]}輸入。",
            )
            continue
        valid_links.append(link)

    children: dict[str, list[str]] = defaultdict(list)
    parents: dict[str, list[str]] = defaultdict(list)
    for link in valid_links:
        children[link.source].append(link.target)
        parents[link.target].append(link.source)

    # 除了 Agent 的工具口，每個輸入只能接一條：Langflow 的單值欄位只會保留其中一個來源
    sources: dict[tuple[str, str], int] = defaultdict(int)
    for link in valid_links:
        sources[(link.target, link.target_port)] += 1
    for (target_id, port), count in sources.items():
        if count > 1 and port != "tools":
            add(
                target_id,
                "multiple_sources",
                f"「{block_label(blocks[target_id])}」的輸入只能接一條連線，目前接了 {count} 條。"
                "請只保留一條，或先用 Agent 把多段內容整理成一段。",
            )

    link_targets = {link.target for link in spec.links}
    for b in spec.blocks:
        if b.type == BlockType.OUTPUT and b.id not in link_targets:
            add(b.id, "unconnected_output", f"「{block_label(b)}」沒有輸入，請接上上游積木。")

    # 當作工具接到 Agent 的積木由呼叫它的 Agent 執行，不走主線
    attached = {link.source for link in valid_links if link.target_port == "tools"}
    for b in spec.blocks:
        if b.id not in attached or b.type == BlockType.TOOL:
            continue
        name = block_label(b)
        if any(link.target == b.id and link.target_port == "in" for link in valid_links):
            add(b.id, "subagent_has_input",
                f"「{name}」已經當作工具接到其他 Agent，不能再接主線的輸入。")
        if any(link.source == b.id and link.source_port != "as_tool" for link in valid_links):
            add(b.id, "subagent_mainline_output",
                f"「{name}」已經當作工具接到其他 Agent，它的輸出不能再接到主線。")
        if b.type == BlockType.AGENT and not str(b.settings.get("when_to_use") or "").strip():
            add(b.id, "missing_when_to_use",
                f"「{name}」當作下屬 Agent 時必須填「什麼時候找它」。")

    reached = _reachable({b.id for b in spec.blocks if b.type in START_TYPES}, children)
    for b in spec.blocks:
        needs_input = bool(BLOCKS[b.type].inputs)
        already_reported = b.type == BlockType.OUTPUT and b.id not in link_targets
        if needs_input and not already_reported and b.id not in reached | attached:
            add(
                b.id,
                "unreachable",
                f"「{block_label(b)}」沒有從流程的起點接過來，執行時不會跑到它。請把它接到流程上。",
            )

    delegates: dict[str, list[str]] = defaultdict(list)
    for link in valid_links:
        if link.source_port == "as_tool":
            delegates[link.source].append(link.target)
    loop = _find_cycle(delegates)
    if loop:
        names = " → ".join(block_label(blocks[b]) for b in loop)
        add(None, "delegation_cycle", f"下屬關係繞成一圈（{names}），請拿掉其中一條工具連線。")
        return issues

    if _has_cycle(blocks, children):
        add(None, "cycle", "流程中有迴圈，請移除讓流程繞回前面積木的連線。")
        return issues

    for b in spec.blocks:
        if b.type in SINGLE_PATH_TYPES:
            if not _is_single_path_boundary(b.id, parents, children):
                add(
                    b.id,
                    "segment_boundary",
                    f"「{block_label(b)}」必須位於所有分支之前：它的上游不能分岔，"
                    "請讓它直接接在輸入後面。",
                )
    return issues


def _reachable(starts: set[str], children: dict[str, list[str]]) -> set[str]:
    seen = set(starts)
    stack = list(starts)
    while stack:
        for nxt in children.get(stack.pop(), []):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def _find_cycle(children: dict[str, list[str]]) -> list[str]:
    """回傳第一個找到的迴圈（頭尾是同一塊積木），沒有就回傳空串列。"""
    state: dict[str, int] = {}
    path: list[str] = []

    def visit(node: str) -> list[str]:
        state[node] = 1
        path.append(node)
        for nxt in children.get(node, []):
            if state.get(nxt) == 1:
                return path[path.index(nxt):] + [nxt]
            if state.get(nxt) is None and (found := visit(nxt)):
                return found
        state[node] = 2
        path.pop()
        return []

    for node in list(children):
        if state.get(node) is None and (found := visit(node)):
            return found
    return []


def _has_cycle(blocks: dict[str, Block], children: dict[str, list[str]]) -> bool:
    state: dict[str, int] = {}

    def visit(node: str) -> bool:
        state[node] = 1
        for nxt in children.get(node, []):
            if state.get(nxt) == 1 or (state.get(nxt) is None and visit(nxt)):
                return True
        state[node] = 2
        return False

    return any(state.get(b) is None and visit(b) for b in blocks)


def _is_single_path_boundary(
    block_id: str, parents: dict[str, list[str]], children: dict[str, list[str]]
) -> bool:
    """切段點的上游必須是一條不分岔的單一路徑。"""
    current = block_id
    while parents.get(current):
        ups = parents[current]
        if len(ups) != 1:
            return False
        up = ups[0]
        if len(children.get(up, [])) != 1:
            return False
        current = up
    return True
