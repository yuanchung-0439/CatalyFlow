import asyncio
import io
import json
import zipfile

import pytest

from catalyflow.api import flows
from catalyflow.config import get_settings
from tests.specs import block, doc_spec, echo_spec, link, text_spec


async def create(client, name="測試流程", spec=None):
    response = await client.post("/api/flows", json={"name": name, "spec": spec or text_spec()})
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_flow_starts_at_version_1(client):
    body = await create(client)
    assert body["name"] == "測試流程" and body["version"] == 1
    detail = (await client.get(f"/api/flows/{body['id']}")).json()
    assert detail["version"] == 1
    assert detail["spec"]["blocks"][1]["type"] == "agent"


async def test_update_creates_version_2_and_keeps_version_1(client):
    flow = await create(client)
    response = await client.put(f"/api/flows/{flow['id']}",
                                json={"name": "改名", "spec": echo_spec()})
    assert response.status_code == 200 and response.json()["version"] == 2
    latest = (await client.get(f"/api/flows/{flow['id']}")).json()
    assert latest["name"] == "改名" and len(latest["spec"]["blocks"]) == 2
    first = (await client.get(f"/api/flows/{flow['id']}", params={"version": 1})).json()
    assert first["version"] == 1 and len(first["spec"]["blocks"]) == 3
    versions = (await client.get(f"/api/flows/{flow['id']}/versions")).json()
    assert [v["number"] for v in versions] == [2, 1]


async def test_concurrent_updates_get_distinct_versions(client, monkeypatch):
    flow = await create(client)
    latest = flows.latest_version_number
    both_read = asyncio.Event()
    reads = []

    async def read_then_wait(session, flow_id):
        number = await latest(session, flow_id)
        reads.append(number)
        if len(reads) == 2:
            both_read.set()
        else:
            try:
                await asyncio.wait_for(both_read.wait(), timeout=0.25)
            except TimeoutError:
                pass
        return number

    monkeypatch.setattr(flows, "latest_version_number", read_then_wait)
    responses = await asyncio.gather(
        *(client.put(f"/api/flows/{flow['id']}", json={"spec": echo_spec()}) for _ in range(2)),
        return_exceptions=True,
    )
    assert [getattr(response, "status_code", None) for response in responses] == [200, 200], (
        responses
    )
    assert sorted(response.json()["version"] for response in responses) == [2, 3]


async def test_invalid_spec_returns_422_with_issues(client):
    spec = text_spec()
    spec["blocks"] = [b for b in spec["blocks"] if b["type"] != "output"]
    spec["links"] = spec["links"][:1]
    response = await client.post("/api/flows", json={"name": "壞流程", "spec": spec})
    assert response.status_code == 422
    assert "missing_output" in [i["code"] for i in response.json()["issues"]]


async def test_malformed_spec_returns_422_with_issues(client):
    spec = text_spec()
    spec["blocks"][0]["type"] = "teleport"
    response = await client.post("/api/flows", json={"name": "格式錯", "spec": spec})
    assert response.status_code == 422
    assert response.json()["issues"][0]["code"] == "invalid_format"


async def test_validate_endpoint_checks_unsaved_spec(client):
    flow = await create(client)
    spec = text_spec()
    spec["links"].append({"source": "ghost", "source_port": "out", "target": "out",
                          "target_port": "in"})
    response = await client.post(f"/api/flows/{flow['id']}/validate", json={"spec": spec})
    assert response.status_code == 200
    assert "unknown_block" in [i["code"] for i in response.json()["issues"]]


async def test_single_segment_export_is_langflow_json(client):
    flow = await create(client)
    response = await client.get(f"/api/flows/{flow['id']}/export")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    exported = json.loads(response.content)
    assert {"nodes", "edges"} <= exported["data"].keys()


async def test_doc_parse_flow_exports_zip_with_two_segments(client):
    flow = await create(client, spec=doc_spec())
    response = await client.get(f"/api/flows/{flow['id']}/export", params={"version": 1})
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = sorted(archive.namelist())
    assert names == ["README.txt", "segment-1.json", "segment-2.json"]
    assert "文件解析" in archive.read("README.txt").decode()
    json.loads(archive.read("segment-2.json"))


async def test_archived_flow_disappears_from_list(client):
    keep = await create(client, name="留下")
    gone = await create(client, name="封存")
    assert (await client.delete(f"/api/flows/{gone['id']}")).status_code == 204
    listed = (await client.get("/api/flows")).json()
    assert [f["id"] for f in listed] == [keep["id"]]
    assert listed[0]["version"] == 1
    assert (await client.get(f"/api/flows/{gone['id']}")).status_code == 404


async def test_unknown_flow_returns_404_with_message(client):
    response = await client.get("/api/flows/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404
    assert "找不到" in response.json()["detail"]
