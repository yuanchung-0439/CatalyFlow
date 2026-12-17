import pytest

from catalyflow.flowspec.model import Block, FlowSpec, Link
from catalyflow.flowspec.validate import validate_flow


def block(bid, btype, **settings):
    return Block(id=bid, type=btype, settings=settings, position={"x": 0, "y": 0})


def link(source, target, source_port="out", target_port="in"):
    return Link(source=source, source_port=source_port, target=target, target_port=target_port)


def spec(blocks, links):
    return FlowSpec(format_version=1, blocks=blocks, links=links)


def codes(issues):
    return [i.code for i in issues]


def basic_flow():
    return spec(
        [
            block("in", "input", kind="text"),
            block("ag", "agent", instructions="摘要", model="breeze2:8b", label="摘要 Agent"),
            block("out", "output"),
        ],
        [link("in", "ag"), link("ag", "out")],
    )


def test_valid_flow_has_no_issues():
    assert validate_flow(basic_flow()) == []


def test_duplicate_block_id():
    s = basic_flow()
    s.blocks.append(s.blocks[1].model_copy())
    issues = validate_flow(s)
    assert [(i.block_id, i.code) for i in issues] == [("ag", "duplicate_block_id")]


@pytest.mark.parametrize("block_id", ["agent__model", "seg12agent", "seg１agent", "handoff"])
def test_reserved_block_id(block_id):
    s = basic_flow()
    s.blocks[1].id = block_id
    s.links = [link("in", block_id), link(block_id, "out")]
    issues = validate_flow(s)
    assert [(i.block_id, i.code) for i in issues] == [(block_id, "invalid_block_id")]
    assert "改名" in issues[0].message


@pytest.mark.parametrize("tool_kind", ["shell", ["calculator"]])
def test_invalid_tool_kind(tool_kind):
    s = basic_flow()
    s.blocks.append(block("t", "tool", tool_kind=tool_kind))
    s.links.append(link("t", "ag", target_port="tools"))
    issues = validate_flow(s)
    assert [(i.block_id, i.code) for i in issues] == [("t", "invalid_setting")]


@pytest.mark.parametrize("mode", ["starts_with", {"mode": "contains"}])
def test_invalid_condition_mode(mode):
    s = basic_flow()
    s.blocks[1] = block("c", "condition", mode=mode, value="合約")
    s.links = [link("in", "c"), link("c", "out", source_port="true")]
    issues = validate_flow(s)
    assert [(i.block_id, i.code) for i in issues] == [("c", "invalid_setting")]


def test_invalid_condition_regex():
    s = basic_flow()
    s.blocks[1] = block("c", "condition", mode="regex", value="合約([")
    s.links = [link("in", "c"), link("c", "out", source_port="true")]
    issues = validate_flow(s)
    assert [(i.block_id, i.code) for i in issues] == [("c", "invalid_setting")]
    assert "正規表示式" in issues[0].message


@pytest.mark.parametrize("top_k", [0, 21, 2.0, 1.5, "4", True, None])
def test_invalid_knowledge_top_k(top_k):
    s = basic_flow()
    s.blocks.append(
        block("kb", "knowledge", knowledge_base_id="kb-x", label="合約檢索", top_k=top_k)
    )
    s.links = [link("in", "kb"), link("kb", "ag"), link("ag", "out")]

    issues = validate_flow(s, known_knowledge_bases={"kb-x"})
    assert [(i.block_id, i.code) for i in issues] == [("kb", "invalid_setting")]
    assert "合約檢索" in issues[0].message and "top_k" in issues[0].message


@pytest.mark.parametrize("temperature", [-0.1, 2.1, "0.5", True, None, float("nan"), float("inf")])
def test_invalid_agent_temperature(temperature):
    s = basic_flow()
    s.blocks[1].settings["temperature"] = temperature

    issues = validate_flow(s)
    assert [(i.block_id, i.code) for i in issues] == [("ag", "invalid_setting")]
    assert "摘要 Agent" in issues[0].message and "temperature" in issues[0].message


@pytest.mark.parametrize(("top_k", "temperature"), [(1, 0), (20, 2), (4, 0.5)])
def test_valid_numeric_settings(top_k, temperature):
    s = basic_flow()
    s.blocks[1].settings["temperature"] = temperature
    s.blocks.append(block("kb", "knowledge", knowledge_base_id="kb-x", top_k=top_k))
    s.links = [link("in", "kb"), link("kb", "ag"), link("ag", "out")]

    assert validate_flow(s, known_knowledge_bases={"kb-x"}) == []


def test_unconnected_output():
    s = basic_flow()
    s.blocks.append(block("unused", "output"))
    issues = validate_flow(s)
    assert [(i.block_id, i.code) for i in issues] == [("unused", "unconnected_output")]


def test_missing_start():
    s = spec(
        [block("ag", "agent", instructions="x", model="m"), block("out", "output")],
        [link("ag", "out")],
    )
    assert "missing_start" in codes(validate_flow(s))


def test_missing_output():
    s = spec(
        [block("in", "input", kind="text"), block("ag", "agent", instructions="x", model="m")],
        [link("in", "ag")],
    )
    assert "missing_output" in codes(validate_flow(s))


def test_link_to_unknown_block():
    s = basic_flow()
    s.links.append(link("ag", "ghost"))
    issues = validate_flow(s)
    assert "unknown_block" in codes(issues)


def test_port_type_mismatch_mentions_document_and_text():
    s = spec(
        [
            block("in", "input", kind="file"),
            block("ag", "agent", instructions="x", model="m"),
            block("out", "output"),
        ],
        [link("in", "ag"), link("ag", "out")],
    )
    issues = [i for i in validate_flow(s) if i.code == "port_type_mismatch"]
    assert issues
    assert "文件" in issues[0].message and "文字" in issues[0].message


def test_cycle():
    s = spec(
        [
            block("in", "input", kind="text"),
            block("a", "agent", instructions="x", model="m"),
            block("b", "agent", instructions="y", model="m"),
            block("out", "output"),
        ],
        [link("in", "a"), link("a", "b"), link("b", "a"), link("b", "out")],
    )
    assert "cycle" in codes(validate_flow(s))


def test_agent_missing_model_points_to_block():
    s = basic_flow()
    del s.blocks[1].settings["model"]
    issues = [i for i in validate_flow(s) if i.code == "missing_setting"]
    assert issues and issues[0].block_id == "ag"
    assert "模型" in issues[0].message and "摘要 Agent" in issues[0].message


def test_phase2_blocks_are_accepted():
    s = basic_flow()
    s.blocks.append(block("ap", "approval"))
    s.blocks.append(block("sf", "safety"))
    s.links = [link("in", "ag"), link("ag", "sf"), link("sf", "ap"), link("ap", "out")]
    assert validate_flow(s) == []


def schedule_flow(**settings):
    s = basic_flow()
    defaults = {"cron": "0 9 * * *", "kind": "text", "text": "今日摘要"}
    s.blocks[0] = block("in", "schedule", **(defaults | settings))
    return s


def test_schedule_start_is_valid():
    assert validate_flow(schedule_flow()) == []


def test_invalid_cron():
    issues = [i for i in validate_flow(schedule_flow(cron="every day")) if i.code == "invalid_cron"]
    assert issues and issues[0].block_id == "in"
    assert "every day" in issues[0].message and "0 9 * * *" in issues[0].message


def test_text_schedule_requires_text():
    issues = validate_flow(schedule_flow(text=""))
    assert [(i.block_id, i.code) for i in issues] == [("in", "missing_setting")]


@pytest.mark.parametrize("settings", [{"retries": 9}, {"retries": -1}, {"retries": "3"},
                                      {"retry_base_seconds": 5}, {"kind": "csv"}])
def test_invalid_schedule_settings(settings):
    assert "invalid_setting" in codes(validate_flow(schedule_flow(**settings)))


def test_file_schedule_outputs_a_document():
    s = spec(
        [block("in", "schedule", cron="*/5 * * * *", kind="file"), block("dp", "doc_parse"),
         block("out", "output")],
        [link("in", "dp"), link("dp", "out")],
    )
    assert validate_flow(s) == []


@pytest.mark.parametrize("settings", [{"threshold": 150}, {"threshold": -1}, {"threshold": "70"},
                                      {"mode": "sometimes"}])
def test_invalid_approval_settings(settings):
    s = basic_flow()
    s.blocks.append(block("ap", "approval", **settings))
    s.links = [link("in", "ag"), link("ag", "ap"), link("ap", "out")]
    assert "invalid_setting" in codes(validate_flow(s))


def test_approval_on_a_branch_is_allowed():
    s = spec(
        [
            block("in", "input", kind="file"),
            block("dp", "doc_parse"),
            block("a1", "agent", instructions="x", model="m"),
            block("ap", "approval"),
            block("o1", "output"),
            block("a2", "agent", instructions="y", model="m"),
            block("o2", "output"),
        ],
        [link("in", "dp"), link("dp", "a1"), link("a1", "ap"), link("ap", "o1"),
         link("dp", "a2"), link("a2", "o2")],
    )
    assert validate_flow(s) == []


def test_missing_start_mentions_schedule():
    issues = validate_flow(spec([block("out", "output")], []))
    assert any(i.code == "missing_start" and "排程觸發" in i.message for i in issues)


def test_doc_parse_after_fan_out_is_a_segment_boundary_error():
    s = spec(
        [
            block("in", "input", kind="file"),
            block("dp", "doc_parse"),
            block("dp2", "doc_parse"),
            block("a", "agent", instructions="x", model="m"),
            block("b", "agent", instructions="y", model="m"),
            block("o1", "output"),
            block("o2", "output"),
        ],
        [
            link("in", "dp"),
            link("in", "dp2"),
            link("dp", "a"),
            link("dp2", "b"),
            link("a", "o1"),
            link("b", "o2"),
        ],
    )
    assert "segment_boundary" in codes(validate_flow(s))


def test_tool_only_connects_to_agent_tools_port():
    s = basic_flow()
    s.blocks.append(block("t", "tool", tool_kind="calculator"))
    s.links.append(link("t", "ag", target_port="tools"))
    assert validate_flow(s) == []
    s.links[-1] = link("t", "out")
    assert "port_type_mismatch" in codes(validate_flow(s))


def test_unknown_knowledge_base():
    s = basic_flow()
    s.blocks.append(block("kb", "knowledge", knowledge_base_id="kb-x"))
    s.links = [link("in", "kb"), link("kb", "ag"), link("ag", "out")]
    assert validate_flow(s, known_knowledge_bases={"kb-y"})[0].code == "unknown_knowledge_base"
    assert validate_flow(s) == []


def test_invalid_knowledge_base_id_type():
    s = basic_flow()
    s.blocks.append(block("kb", "knowledge", knowledge_base_id=[]))
    s.links = [link("in", "kb"), link("kb", "ag"), link("ag", "out")]

    issues = validate_flow(s)
    assert [(issue.block_id, issue.code) for issue in issues] == [("kb", "invalid_setting")]


def test_single_value_input_rejects_second_link():
    s = basic_flow()
    s.blocks.append(block("ag2", "agent", instructions="另一個", model="m"))
    s.links += [link("in", "ag2"), link("ag2", "out")]
    issues = validate_flow(s)
    assert [(i.block_id, i.code) for i in issues] == [("out", "multiple_sources")]
    assert "只能接一條" in issues[0].message


def test_agent_tools_port_accepts_several_tools():
    s = basic_flow()
    s.blocks += [
        block("t1", "tool", tool_kind="calculator"),
        block("t2", "tool", tool_kind="url_reader"),
    ]
    s.links += [link("t1", "ag", target_port="tools"), link("t2", "ag", target_port="tools")]
    assert validate_flow(s) == []


def test_block_not_reachable_from_input():
    s = basic_flow()
    s.blocks += [
        block("ag2", "agent", instructions="孤立", model="m"),
        block("out2", "output"),
    ]
    s.links.append(link("ag2", "out2"))
    issues = validate_flow(s)
    found = [(i.block_id, i.code) for i in issues]
    assert found == [("ag2", "unreachable"), ("out2", "unreachable")]



def team(*extra_links, **sub_settings):
    settings = {"instructions": "查資料", "model": "breeze2:8b", "label": "查資料",
                "when_to_use": "需要查資料時", **sub_settings}
    return spec(
        [block("in", "input", kind="text"),
         block("sup", "agent", instructions="主管", model="breeze2:8b", label="主管"),
         block("res", "agent", **settings),
         block("kb", "knowledge", knowledge_base_id="k", label="說明書"),
         block("out", "output")],
        [link("in", "sup"), link("sup", "out"),
         link("res", "sup", source_port="as_tool", target_port="tools"),
         link("kb", "sup", source_port="as_tool", target_port="tools"), *extra_links],
    )


def test_subagents_and_knowledge_tools_are_not_unreachable():
    assert validate_flow(team()) == []


def test_subagent_with_mainline_input_is_rejected():
    issues = validate_flow(team(link("in", "res")))
    assert "subagent_has_input" in codes(issues)
    message = next(i.message for i in issues if i.code == "subagent_has_input")
    assert message == "「查資料」已經當作工具接到其他 Agent，不能再接主線的輸入。"


def test_subagent_output_on_mainline_is_rejected():
    flow = team()
    flow.blocks.append(block("o2", "output"))
    flow.links.append(link("res", "o2"))
    issues = validate_flow(flow)
    assert [i.message for i in issues if i.code == "subagent_mainline_output"] == [
        "「查資料」已經當作工具接到其他 Agent，它的輸出不能再接到主線。"]


def test_delegation_cycle_is_rejected():
    flow = team()
    flow.blocks.append(block("b", "agent", instructions="b", model="breeze2:8b", label="乙",
                             when_to_use="需要時"))
    flow.links += [link("res", "b", source_port="as_tool", target_port="tools"),
                   link("b", "res", source_port="as_tool", target_port="tools")]
    issues = validate_flow(flow)
    assert codes(issues) == ["delegation_cycle"]
    assert issues[0].message in (
        "下屬關係繞成一圈（查資料 → 乙 → 查資料），請拿掉其中一條工具連線。",
        "下屬關係繞成一圈（乙 → 查資料 → 乙），請拿掉其中一條工具連線。")


def test_subagent_requires_when_to_use():
    issues = validate_flow(team(when_to_use=""))
    assert [i.message for i in issues if i.code == "missing_when_to_use"] == [
        "「查資料」當作下屬 Agent 時必須填「什麼時候找它」。"]
