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
