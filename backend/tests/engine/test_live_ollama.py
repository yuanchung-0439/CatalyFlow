"""用真的 Ollama 跑主管帶兩位下屬（設 CATALYFLOW_LIVE_OLLAMA=1 才執行，約 30 秒）。"""

import pytest

from catalyflow.engine.context import EngineContext
from catalyflow.engine.plan import plan_flow
from catalyflow.engine.run import run_segment
from catalyflow.flowspec.model import FlowSpec
from catalyflow.runner.events import CallEvent
from tests.engine.fakes import Events
from tests.specs import team_spec


@pytest.mark.live_ollama
async def test_supervisor_delegates_with_real_models():
    spec = team_spec(gate=False)
    spec["blocks"][1]["settings"]["instructions"] = (
        "你是研究主管，先找查資料 Agent 查，再找寫稿 Agent 寫，最後回答。")
    [segment] = plan_flow(FlowSpec.model_validate(spec), EngineContext())
    events = Events()
    result = await run_segment(segment, "CatalyFlow 有哪幾種積木？", events)
    assert result.failed_block is None, result.error
    assert any(isinstance(e, CallEvent) and e.status == "done" for e in events)
    assert result.outputs["out"].strip()
