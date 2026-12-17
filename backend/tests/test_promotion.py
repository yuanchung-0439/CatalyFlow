import uuid

from sqlalchemy import select

from catalyflow.db.models import AuditEvent, Comparison, Flow, VersionPromotion
from catalyflow.db.models import TestSet as SavedTestSet
from tests.specs import echo_spec


def stats(accuracy):
    return {
        "accuracy": accuracy, "avg_ms": 10, "passed": 0, "scored": 10,
        "unscorable": 0, "execution_failed": 0, "execution_failed_without_expected": 0,
        "execution_errors": 0,
    }


async def new_flow(client, versions=1):
    flow = (await client.post("/api/flows", json={"name": "f", "spec": echo_spec()})).json()
    for _ in range(versions - 1):
        response = await client.put(f"/api/flows/{flow['id']}", json={"spec": echo_spec()})
        assert response.status_code == 200, response.text
    return uuid.UUID(flow["id"])


async def add_test_set(db, flow_id, name="測試集"):
    async with db() as session:
        test_set = SavedTestSet(flow_id=flow_id, name=name, input_kind="text")
        session.add(test_set)
        await session.commit()
        return test_set.id


async def add_comparison(db, flow_id, test_set_id, a, b, *, acc_a=0.8, acc_b=0.9, regressions=0):
    async with db() as session:
        comparison = Comparison(
            flow_id=flow_id, test_set_id=test_set_id, version_a=a, version_b=b,
            output_block_id="out", scoring={"mode": "exact"}, status="done",
            summary={"a": stats(acc_a), "b": stats(acc_b), "regressions": regressions,
                     "improvements": 0},
        )
        session.add(comparison)
        await session.commit()
        return comparison.id


async def check(client, flow_id, number):
    response = await client.get(f"/api/flows/{flow_id}/versions/{number}/promotion-check")
    assert response.status_code == 200, response.text
    return response.json()


async def promote(client, flow_id, number, reason=None):
    body = {} if reason is None else {"force_reason": reason}
    return await client.post(f"/api/flows/{flow_id}/versions/{number}/promote", json=body)


async def live_of(client, flow_id):
    versions = (await client.get(f"/api/flows/{flow_id}/versions")).json()
    return [v["number"] for v in versions if v["live"]]


async def test_new_flow_version_one_is_live(client):
    flow_id = await new_flow(client)
    assert await live_of(client, flow_id) == [1]
    listed = (await client.get("/api/flows")).json()
    assert listed[0]["live_version"] == 1
    assert (await client.get(f"/api/flows/{flow_id}")).json()["live_version"] == 1


async def test_without_test_sets_promotion_is_allowed(client):
    flow_id = await new_flow(client, versions=2)
    result = await check(client, flow_id, 2)
    assert result["allowed"] and result["code"] == "no_test_sets"
    assert result["message"] == "這個流程還沒有測試集，上線前無法確認有沒有退步。"
    assert (await promote(client, flow_id, 2)).status_code == 200
    assert await live_of(client, flow_id) == [2]


async def test_test_set_without_comparison_blocks(client, db):
    flow_id = await new_flow(client, versions=2)
    await add_test_set(db, flow_id)
    response = await promote(client, flow_id, 2)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "needs_comparison"
    assert await live_of(client, flow_id) == [1]


async def test_regression_blocks_until_forced_with_a_reason(client, db):
    flow_id = await new_flow(client, versions=2)
    test_set_id = await add_test_set(db, flow_id)
    comparison_id = await add_comparison(db, flow_id, test_set_id, 1, 2, regressions=1)
    result = await check(client, flow_id, 2)
    assert not result["allowed"] and result["code"] == "regression"
    assert result["comparison_id"] == str(comparison_id)
    assert (await promote(client, flow_id, 2, "   ")).status_code == 409
    response = await promote(client, flow_id, 2, "退步的那筆是預期結果寫錯")
    assert response.status_code == 200, response.text
    assert await live_of(client, flow_id) == [2]
    async with db() as session:
        promotion = (await session.scalars(
            select(VersionPromotion).order_by(VersionPromotion.created_at.desc()))).first()
        events = (await session.scalars(
            select(AuditEvent).where(AuditEvent.kind == "version_promoted"))).all()
    assert promotion.forced and promotion.reason == "退步的那筆是預期結果寫錯"
    assert promotion.comparison_id == comparison_id
    assert len(events) == 1 and events[0].detail["forced"] is True
    versions = (await client.get(f"/api/flows/{flow_id}/versions")).json()
    assert versions[0]["live"] and versions[0]["promotion"]["forced"]


async def test_score_drop_blocks(client, db):
    flow_id = await new_flow(client, versions=2)
    test_set_id = await add_test_set(db, flow_id)
    await add_comparison(db, flow_id, test_set_id, 1, 2, acc_a=0.9, acc_b=0.8)
    assert (await check(client, flow_id, 2))["code"] == "regression"
    assert (await promote(client, flow_id, 2)).status_code == 409
    assert (await promote(client, flow_id, 2, "已確認整體分數下降")).status_code == 200


async def test_clean_comparison_promotes_and_pins_the_gate_test_set(client, db):
    flow_id = await new_flow(client, versions=2)
    older = await add_test_set(db, flow_id, "舊的")
    test_set_id = await add_test_set(db, flow_id, "新的")
    await add_comparison(db, flow_id, test_set_id, 1, 2)
    assert (await check(client, flow_id, 2))["code"] == "ok"
    assert (await promote(client, flow_id, 2)).status_code == 200
    async with db() as session:
        flow = await session.get(Flow, flow_id)
    assert flow.gate_test_set_id == test_set_id and flow.gate_test_set_id != older


async def test_stale_comparison_cannot_promote_after_live_changed(client, db):
    flow_id = await new_flow(client, versions=3)
    test_set_id = await add_test_set(db, flow_id)
    await add_comparison(db, flow_id, test_set_id, 1, 2)
    await add_comparison(db, flow_id, test_set_id, 1, 3)
    assert (await promote(client, flow_id, 3)).status_code == 200
    result = await check(client, flow_id, 2)
    assert result["code"] == "needs_comparison" and not result["allowed"]
    response = await promote(client, flow_id, 2, "沿用先前的比較")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "needs_comparison"
    assert await live_of(client, flow_id) == [3]


async def test_comparison_without_assessment_counts_must_be_rerun(client, db):
    flow_id = await new_flow(client, versions=2)
    test_set_id = await add_test_set(db, flow_id)
    comparison_id = await add_comparison(db, flow_id, test_set_id, 1, 2)
    async with db() as session:
        comparison = await session.get(Comparison, comparison_id)
        comparison.summary = {
            "a": {"accuracy": 1}, "b": {"accuracy": 1}, "regressions": 0, "improvements": 0,
        }
        await session.commit()
    result = await check(client, flow_id, 2)
    assert result["code"] == "incomplete" and not result["allowed"]
    assert (await promote(client, flow_id, 2, "沿用既有比較")).status_code == 409


async def test_promoting_the_live_version_is_rejected(client):
    flow_id = await new_flow(client)
    response = await promote(client, flow_id, 1)
    assert response.status_code == 400
    assert response.json()["detail"] == "第 1 版已經是上線版。"
