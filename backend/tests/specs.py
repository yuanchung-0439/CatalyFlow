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


def doc_spec():
    return {
        "format_version": 1,
        "blocks": [block("in", "input", kind="file"), block("dp", "doc_parse"),
                   block("ag", "agent", instructions="摘要", model="qwen3:4b-instruct"),
                   block("out", "output")],
        "links": [link("in", "dp"), link("dp", "ag"), link("ag", "out")],
    }
