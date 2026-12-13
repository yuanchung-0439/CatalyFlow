import uuid

from sqlalchemy import select

from catalyflow.db.models import FlowVersion, Run
from tests.specs import echo_spec


async def make_flow(client):
    flow = (await client.post("/api/flows", json={"name": "f", "spec": echo_spec()})).json()
    await client.put(f"/api/flows/{flow['id']}", json={"spec": echo_spec()})  # v2，不上線
    return flow["id"]


async def test_webhook_runs_the_live_version(client, queue, db):
    flow_id = await make_flow(client)
    hook = (await client.post(f"/api/flows/{flow_id}/webhook")).json()
    assert hook["url"] == f"/api/hooks/{hook['token']}" and len(hook["token"]) >= 32
    response = await client.post(hook["url"], json={"text": "來自外部系統"})
    assert response.status_code == 201, response.text
    run_id = uuid.UUID(response.json()["run_ids"][0])
    async with db() as session:
        run = await session.get(Run, run_id)
        version = await session.get(FlowVersion, run.flow_version_id)
    assert run.trigger == "webhook" and version.number == 1
    assert queue.jobs[-1] == ("execute_run", str(run_id))


async def test_rotated_or_disabled_token_is_404(client, queue):
    flow_id = await make_flow(client)
    old = (await client.post(f"/api/flows/{flow_id}/webhook")).json()
    new = (await client.post(f"/api/flows/{flow_id}/webhook")).json()
    assert old["token"] != new["token"]
    assert (await client.post(old["url"], json={"text": "x"})).status_code == 404
    assert (await client.post(new["url"], json={"text": "x"})).status_code == 201
    assert (await client.delete(f"/api/flows/{flow_id}/webhook")).status_code == 204
    assert (await client.post(new["url"], json={"text": "x"})).status_code == 404
    assert (await client.post("/api/hooks/nope", json={"text": "x"})).status_code == 404


async def test_token_is_not_stored_in_plain_text(client, db):
    flow_id = await make_flow(client)
    hook = (await client.post(f"/api/flows/{flow_id}/webhook")).json()
    async with db() as session:
        from catalyflow.db.models import Flow

        query = select(Flow.webhook_token).where(Flow.id == uuid.UUID(flow_id))
        stored = await session.scalar(query)
    assert stored and hook["token"] not in stored


async def test_archived_flow_webhook_is_404(client, queue):
    flow_id = await make_flow(client)
    hook = (await client.post(f"/api/flows/{flow_id}/webhook")).json()
    await client.delete(f"/api/flows/{flow_id}")
    assert (await client.post(hook["url"], json={"text": "x"})).status_code == 404
