import json

import pytest

from catalyflow.config import get_settings
from tests.specs import doc_spec, echo_spec


async def flow_with_spec(client, spec):
    response = await client.post("/api/flows", json={"name": "測試流程", "spec": spec})
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("案例.csv", "input,expected\n乙,回答\n甲,\n".encode()),
        ("案例.csv", "input,expected\n乙,回答\n甲,\n".encode("utf-8-sig")),
        ("案例.json", json.dumps([
            {"input": "乙", "expected": "回答"}, {"input": "甲"},
        ]).encode()),
    ],
)
async def test_upload_lists_and_reads_ordered_test_cases(client, filename, data):
    flow_id = await flow_with_spec(client, echo_spec())
    url = f"/api/flows/{flow_id}/test-sets"
    response = await client.post(url, data={"name": "客服案例"}, files={"cases": (filename, data)})
    assert response.status_code == 201, response.text
    test_set_id = response.json()["id"]
    [listed] = (await client.get(url)).json()
    assert listed["id"] == test_set_id
    assert listed["name"] == "客服案例" and listed["input_kind"] == "text"
    detail = (await client.get(f"/api/test-sets/{test_set_id}")).json()
    assert [(case["input_text"], case["expected"]) for case in detail["cases"]] == [
        ("乙", "回答"), ("甲", None),
    ]
    assert (await client.delete(f"/api/test-sets/{test_set_id}")).status_code == 204
    assert (await client.get(f"/api/test-sets/{test_set_id}")).status_code == 404
    assert (await client.get(url)).json() == []


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"input,expected\n", "測試集沒有任何案例，請確認 CSV 有標題列 input,expected。"),
        (b"input,expected\n" + b"x,y\n" * 501, "500"),
        (b"wrong,expected\nx,y\n", "input,expected"),
    ],
)
async def test_upload_rejects_invalid_case_lists(client, data, message):
    flow_id = await flow_with_spec(client, echo_spec())
    response = await client.post(
        f"/api/flows/{flow_id}/test-sets",
        data={"name": "客服案例"}, files={"cases": ("cases.csv", data)},
    )
    assert response.status_code == 400, response.text
    assert message in response.json()["detail"]


async def test_file_dataset_lists_every_missing_filename(client):
    flow_id = await flow_with_spec(client, doc_spec())
    response = await client.post(
        f"/api/flows/{flow_id}/test-sets",
        data={"name": "文件案例"},
        files=[
            ("cases", ("cases.csv", "input,expected\n合約.pdf,甲\n發票.txt,乙\n附件.txt,丙\n")),
            ("files", ("附件.txt", b"document")),
        ],
    )
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert "合約.pdf" in detail and "發票.txt" in detail
    assert "附件.txt" not in detail


async def test_file_dataset_stores_uploads_and_removes_them_on_delete(client):
    flow_id = await flow_with_spec(client, doc_spec())
    response = await client.post(
        f"/api/flows/{flow_id}/test-sets",
        data={"name": "文件案例"},
        files=[
            ("cases", ("cases.csv", "input,expected\n掃描.JPG,合約\n")),
            ("files", ("掃描.JPG", b"image")),
        ],
    )
    assert response.status_code == 201, response.text
    test_set_id = response.json()["id"]
    directory = get_settings().data_dir / "testsets" / test_set_id
    [saved] = directory.rglob("*.jpeg")
    assert saved.read_bytes() == b"image"
    detail = (await client.get(f"/api/test-sets/{test_set_id}")).json()
    assert detail["input_kind"] == "file"
    [case] = detail["cases"]
    assert case["input_file"] == "掃描.JPG" and case["input_text"] is None
    assert (await client.delete(f"/api/test-sets/{test_set_id}")).status_code == 204
    assert not directory.exists()


async def test_text_dataset_originals_are_private_and_removed_on_delete(client):
    flow_id = await flow_with_spec(client, echo_spec())
    raw = "testing@example.com"
    response = await client.post(
        f"/api/flows/{flow_id}/test-sets",
        data={"name": "文字案例"},
        files={"cases": ("cases.csv", f"input,expected\n{raw},{raw}\n")},
    )
    assert response.status_code == 201, response.text
    test_set_id = response.json()["id"]
    directory = get_settings().data_dir / "testsets" / test_set_id
    [saved] = directory.iterdir()
    assert raw in saved.read_text()
    assert saved.stat().st_mode & 0o777 == 0o600
    assert (await client.delete(f"/api/test-sets/{test_set_id}")).status_code == 204
    assert not directory.exists()
