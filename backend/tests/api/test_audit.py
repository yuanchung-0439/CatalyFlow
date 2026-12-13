import uuid

from catalyflow.audit import record_audit


async def test_record_audit_masks_every_string(db):
    async with db() as session:
        await record_audit(
            session, "security_block", summary="攔下 A123456789",
            detail={"excerpt": "電話 0912345678", "nested": [{"x": "a@b.co"}], "n": 3},
        )
        await session.commit()
    async with db() as session:
        from sqlalchemy import select

        from catalyflow.audit import AuditEvent

        event = (await session.scalars(select(AuditEvent))).one()
    assert event.summary == "攔下 [身分證字號_1]"
    assert event.detail == {"excerpt": "電話 [手機號碼_1]", "nested": [{"x": "[Email_1]"}], "n": 3}
    assert event.actor == "system"


async def test_audit_api_filters_and_orders_newest_first(client, db):
    run_id = uuid.uuid4()
    async with db() as session:
        await record_audit(session, "security_block", summary="第一筆")
        await record_audit(session, "approval_decision", summary="第二筆", actor="console")
        await record_audit(session, "security_block", summary="第三筆", detail={"run": str(run_id)})
        await session.commit()
    items = (await client.get("/api/audit")).json()
    assert [i["summary"] for i in items] == ["第三筆", "第二筆", "第一筆"]
    assert set(items[0]) >= {"id", "created_at", "kind", "run_id", "flow_id", "actor", "summary",
                             "detail"}
    blocks = (await client.get("/api/audit", params={"kind": "security_block", "limit": 1})).json()
    assert [i["summary"] for i in blocks] == ["第三筆"]
    assert (await client.get("/api/audit", params={"kind": "nope"})).status_code == 400
    assert (await client.get("/api/audit", params={"limit": 0})).status_code == 422
