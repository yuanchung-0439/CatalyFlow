from catalyflow.engine.agent import run_agent
from catalyflow.engine.plan import plan_flow
from tests.engine.fakes import Events, FakeChat, context, spec_of, tool_reply
from tests.specs import block, link


def calculator_flow():
    return spec_of({
        "blocks": [block("in", "input", kind="text"),
                   block("ag", "agent", instructions="算數", model="breeze2:8b"),
                   block("calc", "tool", tool_kind="calculator"), block("out", "output")],
        "links": [link("in", "ag"), link("calc", "ag", target_port="tools"),
                  link("ag", "out")],
    })


async def test_agent_calls_calculator_and_returns_final_answer():
    chat = FakeChat(tool_reply(("calculator", {"expression": "2*3"})), "答案是 6")
    [segment] = plan_flow(calculator_flow(), context(chat))
    agent = next(b for b in segment.spec.blocks if b.id == "ag")
    answer = await run_agent(agent, "2 乘 3？", segment, Events())
    sent_messages = chat.calls[1]["messages"]
    assert answer == "答案是 6"
    assert sent_messages[-1] == {"role": "tool", "tool_name": "calculator", "content": "6"}
    assert [t["function"]["name"] for t in chat.calls[0]["tools"]] == ["calculator"]


async def test_agent_emits_call_events_for_each_tool_use():
    from catalyflow.runner.events import CallEvent

    chat = FakeChat(tool_reply(("calculator", {"expression": "2*3"})), "答案是 6")
    [segment] = plan_flow(calculator_flow(), context(chat))
    agent = next(b for b in segment.spec.blocks if b.id == "ag")
    events = Events()
    await run_agent(agent, "2 乘 3？", segment, events)
    calls = [e for e in events if isinstance(e, CallEvent)]
    assert [(c.caller, c.callee, c.seq, c.status) for c in calls] == [
        ("ag", "calc", 1, "running"), ("ag", "calc", 1, "done")]
    assert calls[0].task == "2*3" and calls[1].result == "6"
    assert calls[1].elapsed_ms is not None


def team_segment(chat, gate=False, **overrides):
    from tests.specs import team_spec

    [segment] = plan_flow(spec_of(team_spec(gate=gate)), context(chat, **overrides))
    return segment, {b.id: b for b in segment.spec.blocks}


async def test_supervisor_delegates_to_subagent_and_gets_its_answer():
    from catalyflow.runner.events import CallEvent

    chat = FakeChat(tool_reply(("agent_1", {"task": "查積木"})), "十種", "共有十種")
    segment, blocks = team_segment(chat)
    events = Events()
    answer = await run_agent(blocks["sup"], "有幾種積木？", segment, events)
    assert answer == "共有十種"
    assert [t["function"]["name"] for t in chat.calls[0]["tools"]] == ["agent_1", "agent_2"]
    assert chat.calls[0]["tools"][0]["function"]["description"] == "查資料：需要查資料時"
    assert chat.calls[1]["model"] == "breeze2:8b"
    assert chat.calls[1]["messages"] == [{"role": "system", "content": "查資料"},
                                         {"role": "user", "content": "查積木"}]
    calls = [e for e in events if isinstance(e, CallEvent)]
    assert [(c.caller, c.callee, c.seq, c.status) for c in calls] == [
        ("sup", "res", 1, "running"), ("sup", "res", 1, "done")]
    assert calls[0].task == "查積木" and calls[1].result == "十種"
    assert [p for p in events.pairs() if p[0] == "res"] == [("res", "running"), ("res", "done")]


async def test_knowledge_as_tool_returns_found_passages():
    spec = spec_of({
        "blocks": [block("in", "input", kind="text"),
                   block("ag", "agent", instructions="答", model="breeze2:8b"),
                   block("kb", "knowledge", knowledge_base_id="k1", label="說明書"),
                   block("out", "output")],
        "links": [link("in", "ag"), link("ag", "out"),
                  link("kb", "ag", source_port="as_tool", target_port="tools")],
    })
    chat = FakeChat(tool_reply(("knowledge_1", {"query": "積木"})), "好")
    [segment] = plan_flow(spec, context(chat))
    agent = next(b for b in spec.blocks if b.id == "ag")
    await run_agent(agent, "問", segment, Events())
    definition = chat.calls[0]["tools"][0]["function"]
    assert definition["description"] == "說明書：需要查「說明書」的資料時"
    assert chat.calls[1]["messages"][-1]["content"] == "甲\n---\n乙"


async def test_unknown_tool_and_bad_arguments_go_back_to_the_model():
    from catalyflow.runner.events import CallEvent

    chat = FakeChat(tool_reply(("search_web", {"q": "x"}), ("agent_1", "{壞掉"),
                               ("agent_2", {})), "最後回答")
    segment, blocks = team_segment(chat)
    events = Events()
    answer = await run_agent(blocks["sup"], "問", segment, events)
    results = [m["content"] for m in chat.calls[1]["messages"] if m["role"] == "tool"]
    assert answer == "最後回答"
    assert results == ["沒有名為「search_web」的工具，可用的工具：agent_1、agent_2。",
                       "工具參數格式不正確：需要 task。", "工具參數格式不正確：需要 task。"]
    statuses = [c.status for c in events if isinstance(c, CallEvent) and c.status != "running"]
    assert statuses == ["failed", "failed", "failed"]


async def test_tool_call_limit_forces_a_final_answer():
    from catalyflow.runner.events import CallEvent

    replies = [tool_reply(("calculator", {"expression": "1+1"}))] * 20
    chat = FakeChat(*replies)
    [segment] = plan_flow(calculator_flow(), context(chat))
    agent = next(b for b in segment.spec.blocks if b.id == "ag")
    events = Events()
    await run_agent(agent, "算", segment, events)
    assert len(chat.calls) == 9 and chat.calls[8]["tools"] is None
    assert chat.calls[8]["messages"][-1] == {
        "role": "user", "content": "已達工具呼叫上限，請根據目前資料直接回答。"}
    limit = [e for e in events if isinstance(e, CallEvent) and e.status == "limit"]
    assert [(e.caller, e.callee, e.seq) for e in limit] == [("ag", "ag", 9)]
    assert limit[0].result == "已達工具呼叫上限（8 次），以目前資料收尾。"


async def test_subagent_failure_is_reported_to_the_supervisor():
    import httpx

    from catalyflow.runner.events import CallEvent

    chat = FakeChat(tool_reply(("agent_1", {"task": "查"})), httpx.ReadError("斷線"), "我自己答")
    segment, blocks = team_segment(chat)
    events = Events()
    answer = await run_agent(blocks["sup"], "問", segment, events)
    assert answer == "我自己答"
    tool_result = chat.calls[2]["messages"][-1]["content"]
    assert tool_result == "（下屬執行失敗：這一步執行失敗：斷線。請檢查積木設定與輸入後重試。）"
    assert [c.status for c in events if isinstance(c, CallEvent)] == ["running", "failed"]


async def test_ollama_unreachable_inside_subagent_fails_the_run():
    from catalyflow.engine.ollama_api import OllamaUnavailable
    from catalyflow.engine.run import run_segment

    message = "無法連線到 Ollama（http://x），請確認 Ollama 正在執行"
    chat = FakeChat(tool_reply(("agent_1", {"task": "查"})), OllamaUnavailable(message))
    segment, _ = team_segment(chat)
    result = await run_segment(segment, "問", Events())
    assert (result.failed_block, result.error) == ("sup", message)


async def test_subagent_called_twice_keeps_every_tool_call():
    """下屬被找兩次時，它每一輪的工具呼叫都要各自留下紀錄，不能互相覆蓋。"""
    from catalyflow.runner.events import CallEvent
    from tests.specs import team_spec

    data = team_spec(gate=False)
    data["blocks"].append(block("calc", "tool", tool_kind="calculator"))
    data["links"].append(link("calc", "res", target_port="tools"))
    chat = FakeChat(
        tool_reply(("agent_1", {"task": "算 1+1"})),
        tool_reply(("calculator", {"expression": "1+1"})), "2",
        tool_reply(("agent_1", {"task": "算 2+2"})),
        tool_reply(("calculator", {"expression": "2+2"})), "4",
        "兩題分別是 2 和 4",
    )
    [segment] = plan_flow(spec_of(data), context(chat))
    sup = next(b for b in segment.spec.blocks if b.id == "sup")
    events = Events()
    await run_agent(sup, "幫我算兩題", segment, events)
    done = [(e.caller, e.callee, e.seq) for e in events
            if isinstance(e, CallEvent) and e.status == "done"]
    assert [c for c in done if c[0] == "res"] == [("res", "calc", 1), ("res", "calc", 2)]
    assert [c for c in done if c[0] == "sup"] == [("sup", "res", 1), ("sup", "res", 2)]
