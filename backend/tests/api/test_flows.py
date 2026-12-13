import asyncio
import io
import json
import uuid
import zipfile

import pytest

from catalyflow.api import flows
from catalyflow.config import get_settings
from catalyflow.db.models import FlowVersion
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


async def test_rename_changes_name_without_creating_version(client):
    flow = await create(client)
    url = f"/api/flows/{flow['id']}"
    assert (await client.put(url, json={"spec": echo_spec()})).status_code == 200
    saved = (await client.get(url)).json()

    response = await client.patch(url, json={"name": "  新名稱  "})
    assert response.status_code == 200
    assert response.json() == {"id": flow["id"], "name": "新名稱", "version": 2}
    latest = (await client.get(url)).json()
    assert latest["name"] == "新名稱" and latest["spec"] == saved["spec"]
    versions = (await client.get(f"{url}/versions")).json()
    assert [v["number"] for v in versions] == [2, 1]


async def test_rename_rejects_blank_name(client):
    flow = await create(client)
    url = f"/api/flows/{flow['id']}"

    response = await client.patch(url, json={"name": " \t　"})
    assert response.status_code == 400
    assert response.json()["detail"] == "請輸入流程名稱。"
    assert (await client.get(url)).json()["name"] == flow["name"]


async def test_concurrent_updates_from_same_base_reject_one(client):
    flow = await create(client)
    url = f"/api/flows/{flow['id']}"
    names = ["甲的流程", "乙的流程"]

    responses = await asyncio.gather(*(
        client.put(url, json={"name": name, "spec": echo_spec(), "base_version": 1})
        for name in names
    ))
    assert sorted(response.status_code for response in responses) == [200, 409]
    saved = next(response for response in responses if response.status_code == 200)
    conflict = next(response for response in responses if response.status_code == 409)
    assert saved.json() == {"version": 2}
    assert conflict.json()["detail"] == (
        "這個流程已在別處更新為第 2 版。請重新整理頁面，確認內容後再儲存。"
    )
    latest = (await client.get(url)).json()
    assert latest["name"] == names[responses.index(saved)]
    assert latest["version"] == 2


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


@pytest.mark.parametrize("segments", [1, 2])
async def test_knowledge_export_omits_database_url_and_includes_setup(client, segments):
    created = await client.post("/api/knowledge-bases", json={"name": "合約"})
    assert created.status_code == 201
    kb = block("kb", "knowledge", knowledge_base_id=created.json()["id"])
    spec = echo_spec() if segments == 1 else doc_spec()
    if segments == 1:
        spec["blocks"].insert(1, kb)
        spec["links"] = [link("in", "kb"), link("kb", "out")]
    else:
        spec["blocks"][2] = kb
        spec["links"] = [link("in", "dp"), link("dp", "kb"), link("kb", "out")]
    flow = await create(client, spec=spec)
    response = await client.get(f"/api/flows/{flow['id']}/export")
    assert response.status_code == 200
    if response.headers["content-type"] == "application/json":
        data = response.content
        leaked = get_settings().sync_database_url.encode() in data
        assert not leaked, "匯出的 JSON 包含資料庫連線字串"
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert sorted(archive.namelist()) == [
            "README.txt", *(f"segment-{i}.json" for i in range(1, segments + 1))
        ]
        urls = []
        for i in range(1, segments + 1):
            data = archive.read(f"segment-{i}.json")
            leaked = get_settings().sync_database_url.encode() in data
            assert not leaked, f"匯出的第 {i} 段包含資料庫連線字串"
            for node in json.loads(data)["data"]["nodes"]:
                if node["data"]["type"] == "pgvector":
                    urls.append(node["data"]["node"]["template"]["pg_server_url"])
        assert [(url["value"], url["load_from_db"]) for url in urls] == [("", False)]
        readme = archive.read("README.txt").decode()
        assert "Langflow" in readme and "自行填入 PostgreSQL 連線字串" in readme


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


async def test_flow_list_has_block_types_and_last_run(client, queue):
    flow = await create(client, spec=echo_spec())
    listed = (await client.get("/api/flows")).json()
    assert listed[0]["block_types"] == ["input", "output"]
    assert listed[0]["last_run"] is None
    started = await client.post(f"/api/flows/{flow['id']}/runs", json={"text": "hi"})
    assert started.status_code == 201
    listed = (await client.get("/api/flows")).json()
    assert listed[0]["last_run"]["status"] == "queued"
    assert listed[0]["last_run"]["created_at"]


async def test_flow_stats_count_langflow_components_without_segment_plumbing(client):
    flow = await create(client, spec=doc_spec())
    stats = (await client.get(f"/api/flows/{flow['id']}/stats")).json()
    # 輸入 1 + 文件解析 3 + Agent 2 + 輸出 1；段與段之間的接手節點不算
    assert stats == {"blocks": 4, "components": 7, "links": 6, "segments": 2}


@pytest.mark.parametrize(
    ("invalid_value", "issue_code", "block_id"),
    [
        ("missing_output", "missing_output", None),
        ("temperature", "invalid_setting", "ag"),
        ("knowledge_base_id", "invalid_setting", "kb"),
        ("block_type", "invalid_format", None),
    ],
)
async def test_flow_stats_returns_issues_for_uncompilable_version(
    client, db, invalid_value, issue_code, block_id
):
    flow = await create(client)
    url = f"/api/flows/{flow['id']}/stats"
    spec = text_spec()
    if invalid_value == "missing_output":
        spec["blocks"].pop()
        spec["links"].pop()
    elif invalid_value == "temperature":
        spec["blocks"][1]["settings"]["temperature"] = "高溫"
    elif invalid_value == "knowledge_base_id":
        spec["blocks"].insert(1, block("kb", "knowledge", knowledge_base_id=[]))
        spec["links"] = [link("in", "kb"), link("kb", "ag"), link("ag", "out")]
    else:
        spec["blocks"][1]["type"] = "unknown"
    async with db() as session:
        session.add(FlowVersion(flow_id=uuid.UUID(flow["id"]), number=2, spec=spec))
        await session.commit()

    response = await client.get(url, params={"version": 2})
    assert response.status_code == 422
    issues = response.json()["issues"]
    assert [issue["code"] for issue in issues] == [issue_code]
    assert issues[0]["block_id"] == block_id
    if invalid_value == "temperature":
        assert "Agent" in issues[0]["message"] and "temperature" in issues[0]["message"]
    elif invalid_value == "knowledge_base_id":
        assert "知識庫" in issues[0]["message"] and "重新選擇" in issues[0]["message"]
    assert (await client.get(url, params={"version": 1})).status_code == 200


async def test_gate_flow_export_explains_each_segment(client):

    spec = {"format_version": 1,
            "blocks": [block("in", "input", kind="text"),
                       block("ag", "agent", instructions="x", model="qwen3:4b-instruct"),
                       block("ap", "approval"), block("out", "output")],
            "links": [link("in", "ag"), link("ag", "ap"), link("ap", "out")]}
    flow_id = (await client.post("/api/flows", json={"name": "審核", "spec": spec})).json()["id"]
    response = await client.get(f"/api/flows/{flow_id}/export")
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert sorted(archive.namelist()) == ["README.txt", "segment-1.json", "segment-2.json"]
    readme = archive.read("README.txt").decode()
    assert "人工審核" in readme and "segment-2.json" in readme
