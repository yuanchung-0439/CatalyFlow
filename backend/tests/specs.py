"""測試共用的 CatalyFlow 流程範例（JSON 形式）。"""


def block(bid, btype, **settings):
    return {"id": bid, "type": btype, "settings": settings, "position": {"x": 0, "y": 0}}


def link(source, target, source_port="out", target_port="in"):
    return {"source": source, "source_port": source_port, "target": target,
            "target_port": target_port}


def text_spec(instructions="只回答一個詞。", model="qwen3:4b-instruct"):
    return {
        "format_version": 1,
        "blocks": [block("in", "input", kind="text"),
                   block("ag", "agent", instructions=instructions, model=model),
                   block("out", "output")],
        "links": [link("in", "ag"), link("ag", "out")],
    }


def echo_spec():
    """不需要模型的最小流程：輸入直接輸出。"""
    return {
        "format_version": 1,
        "blocks": [block("in", "input", kind="text"), block("out", "output")],
        "links": [link("in", "out")],
    }


def schedule_spec(kind="text", cron="*/5 * * * *", **settings):
    spec = echo_spec() if kind == "text" else doc_spec()
    if kind == "text":
        settings.setdefault("text", "上線版固定輸入")
    spec["blocks"][0] = block("in", "schedule", kind=kind, cron=cron, **settings)
    return spec


def doc_spec():
    return {
        "format_version": 1,
        "blocks": [block("in", "input", kind="file"), block("dp", "doc_parse"),
                   block("ag", "agent", instructions="摘要", model="qwen3:4b-instruct"),
                   block("out", "output")],
        "links": [link("in", "dp"), link("dp", "ag"), link("ag", "out")],
    }


def branch_approval_spec():
    """文件解析後分兩路，只有 a1 那一路接人工審核。"""
    return {
        "format_version": 1,
        "blocks": [block("in", "input", kind="file"), block("dp", "doc_parse"),
                   block("a1", "agent", instructions="摘要", model="qwen3:4b-instruct"),
                   block("ap", "approval"), block("o1", "output"),
                   block("a2", "agent", instructions="分類", model="qwen3:4b-instruct"),
                   block("o2", "output")],
        "links": [link("in", "dp"), link("dp", "a1"), link("a1", "ap"), link("ap", "o1"),
                  link("dp", "a2"), link("a2", "o2")],
    }


def condition_gate_spec():
    """條件為否時才經過人工審核。"""
    return {
        "format_version": 1,
        "blocks": [block("in", "input", kind="text"),
                   block("c", "condition", mode="contains", value="合約"),
                   block("ap", "approval"), block("o1", "output"), block("o2", "output")],
        "links": [link("in", "c"), link("c", "ap", source_port="false"), link("ap", "o1"),
                  link("c", "o2", source_port="true")],
    }


def parse_then_safety_spec():
    return {
        "format_version": 1,
        "blocks": [block("in", "input", kind="file"), block("dp", "doc_parse"),
                   block("sf", "safety"),
                   block("ag", "agent", instructions="摘要", model="qwen3:4b-instruct"),
                   block("out", "output")],
        "links": [link("in", "dp"), link("dp", "sf"), link("sf", "ag"), link("ag", "out")],
    }


def team_spec(gate=True):
    """主管 Agent 帶兩位下屬（查資料、寫稿）；gate=True 時主管放在人工審核之後。"""
    blocks = [block("in", "input", kind="text"),
              block("sup", "agent", instructions="你是主管", model="qwen3:4b-instruct",
                    label="主管"),
              block("res", "agent", instructions="查資料", model="breeze2:8b", label="查資料",
                    when_to_use="需要查資料時"),
              block("wri", "agent", instructions="寫稿", model="breeze2:8b", label="寫稿",
                    when_to_use="需要寫成回答時"),
              block("out", "output")]
    links = [link("res", "sup", source_port="as_tool", target_port="tools"),
             link("wri", "sup", source_port="as_tool", target_port="tools"),
             link("sup", "out")]
    if gate:
        blocks.insert(1, block("ap", "approval", mode="always"))
        links += [link("in", "ap"), link("ap", "sup")]
    else:
        links.append(link("in", "sup"))
    return {"format_version": 1, "blocks": blocks, "links": links}
