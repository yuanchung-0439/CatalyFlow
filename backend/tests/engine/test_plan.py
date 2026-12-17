import pytest

from catalyflow.engine.plan import FlowInvalid, plan_flow
from tests.engine.fakes import context, spec_of
from tests.specs import block, link


def test_plan_marks_passthrough_and_output_blocks():
    spec = spec_of({
        "blocks": [block("in", "input", kind="text"), block("ap", "approval"),
                   block("sf", "safety"), block("out", "output")],
        "links": [link("in", "ap"), link("ap", "sf"), link("sf", "out")],
    })
    segments = plan_flow(spec, context())
    assert segments[0].exits == ["ap"] and segments[0].passthrough == []
    assert segments[0].block_ids == ["in"] and segments[0].output_blocks == []
    assert segments[1].entry_block == "ap" and segments[1].block_ids == []
    assert segments[1].exits == ["sf"] and segments[1].passthrough == ["sf"]
    assert segments[2].entry_block == "sf" and segments[2].output_blocks == ["out"]


def test_plan_rejects_invalid_flow():
    spec = spec_of({"blocks": [block("in", "input", kind="text")], "links": []})
    with pytest.raises(FlowInvalid) as caught:
        plan_flow(spec, context())
    assert "missing_output" in [issue.code for issue in caught.value.issues]


def test_subagent_runs_in_the_segment_of_its_supervisor():
    from tests.specs import team_spec

    segments = plan_flow(spec_of(team_spec()), context())
    assert segments[0].block_ids == ["in"]
    assert set(segments[1].block_ids) == {"sup", "out", "res", "wri"}
    assert segments[1].output_blocks == ["out"]
