import uuid

from catalyflow.runner import rawstore


async def test_input_round_trip_and_purge():
    run_id = uuid.uuid4()
    await rawstore.put_input(run_id, "原文 A123456789")
    await rawstore.put_pending(run_id, "ap", "待審原文", {})
    assert await rawstore.get_input(run_id) == "原文 A123456789"
    await rawstore.purge(run_id)
    assert await rawstore.get_input(run_id) is None
    assert await rawstore.take_pending(run_id, "ap") is None


async def test_take_pending_reads_once():
    run_id = uuid.uuid4()
    originals = {"[身分證字號_1]": "A123456789"}
    await rawstore.put_pending(run_id, "ap", "待審原文 A123456789", originals)
    assert await rawstore.has_pending(run_id, "ap")
    assert await rawstore.peek_pending(run_id, "ap") == ("待審原文 A123456789", originals)
    assert await rawstore.take_pending(run_id, "ap") == ("待審原文 A123456789", originals)
    assert await rawstore.take_pending(run_id, "ap") is None
    assert not await rawstore.has_pending(run_id, "ap")


async def test_keys_expire():
    run_id = uuid.uuid4()
    await rawstore.put_input(run_id, "x")
    await rawstore.put_pending(run_id, "ap", "y", {})
    client = rawstore.redis_client()
    assert 0 < await client.ttl(rawstore.input_key(run_id)) <= 168 * 3600
    assert 0 < await client.ttl(rawstore.pending_key(run_id, "ap")) <= 72 * 3600
    await rawstore.purge(run_id)
