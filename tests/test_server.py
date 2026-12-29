"""Milestone 3 Stages 2-3 tests: tx_id idempotency, WebSocket resume, slow-subscriber isolation."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import websockets

from ripple import ZSet
from server.store import DurableStore, zset_from_json
from server.ws_server import RippleServer


def test_durable_store_tx_id_idempotency_across_restart_and_checkpoint(
    tmp_path: Path,
) -> None:
    store = DurableStore(tmp_path, checkpoint_interval=5)
    r1 = store.execute_ddl("CREATE TABLE items (id INTEGER, cents INTEGER)", tx_id="ddl-1")
    assert r1.seq == 1 and not r1.duplicate

    # Retry same DDL tx_id -> duplicate, no error, same seq.
    r1_dup = store.execute_ddl("CREATE TABLE items (id INTEGER, cents INTEGER)", tx_id="ddl-1")
    assert r1_dup.seq == 1 and r1_dup.duplicate

    r2 = store.apply({"items": ZSet({(1, 100): 1})}, tx_id="tx-1")
    assert r2.seq == 2 and not r2.duplicate
    assert store.db.table_state("items") == ZSet({(1, 100): 1})

    # Retry same apply tx_id -> NOT applied twice!
    r2_dup = store.apply({"items": ZSet({(1, 100): 1})}, tx_id="tx-1")
    assert r2_dup.seq == 2 and r2_dup.duplicate
    assert store.db.table_state("items") == ZSet({(1, 100): 1})

    # Checkpoint and restart.
    store.checkpoint()
    store.close()

    restarted = DurableStore(tmp_path, checkpoint_interval=5)
    # Retry tx-1 after checkpoint + restart -> STILL deduplicated!
    r2_after = restarted.apply({"items": ZSet({(1, 100): 1})}, tx_id="tx-1")
    assert r2_after.seq == 2 and r2_after.duplicate
    assert restarted.db.table_state("items") == ZSet({(1, 100): 1})
    restarted.close()


def test_ws_snapshot_numbered_deltas_and_gapless_reconnect(tmp_path: Path) -> None:
    async def _run() -> None:
        srv = RippleServer(tmp_path, delta_history_limit=5)
        await srv.start()
        try:
            async with websockets.connect(srv.url) as writer:
                # Create table & live view
                await writer.send(
                    json.dumps(
                        {
                            "type": "ddl",
                            "tx_id": "d1",
                            "sql": "CREATE TABLE sales (region TEXT, cents INTEGER)",
                        }
                    )
                )
                ack1 = json.loads(await writer.recv())
                assert ack1["type"] == "ack" and ack1["seq"] == 1

                await writer.send(
                    json.dumps(
                        {
                            "type": "ddl",
                            "tx_id": "d2",
                            "sql": "CREATE LIVE VIEW by_region AS SELECT region, COUNT(*) AS cnt, SUM(cents) AS total FROM sales GROUP BY region",
                        }
                    )
                )
                ack2 = json.loads(await writer.recv())
                assert ack2["type"] == "ack" and ack2["seq"] == 2

                # Initial write before subscriber connects
                await writer.send(
                    json.dumps(
                        {
                            "type": "apply",
                            "tx_id": "t1",
                            "changes": {"sales": [[["east", 100], 1]]},
                        }
                    )
                )
                ack3 = json.loads(await writer.recv())
                assert ack3["seq"] == 3

                # Subscriber connects -> receives snapshot at seq 3
                async with websockets.connect(srv.url) as sub:
                    await sub.send(json.dumps({"type": "subscribe", "view": "by_region"}))
                    snap = json.loads(await sub.recv())
                    assert snap["type"] == "snapshot"
                    assert snap["seq"] == 3
                    assert zset_from_json(snap["rows"]) == ZSet({("east", 1, 100): 1})

                    # Live delta arrives at seq 4
                    await writer.send(
                        json.dumps(
                            {
                                "type": "apply",
                                "tx_id": "t2",
                                "changes": {"sales": [[["east", 200], 1]]},
                            }
                        )
                    )
                    ack4 = json.loads(await writer.recv())
                    assert ack4["seq"] == 4
                    d4 = json.loads(await sub.recv())
                    assert d4["type"] == "delta" and d4["seq"] == 4

                # Subscriber disconnected at seq 4; apply seq 5 & 6 while offline
                for i, tx in enumerate(["t3", "t4"], start=5):
                    await writer.send(
                        json.dumps(
                            {
                                "type": "apply",
                                "tx_id": tx,
                                "changes": {"sales": [[["west", i * 10], 1]]},
                            }
                        )
                    )
                    ack = json.loads(await writer.recv())
                    assert ack["seq"] == i

                # Reconnect with last_seq=4 -> gapless resume (seqs 5 and 6, no duplicate 4!)
                async with websockets.connect(srv.url) as sub2:
                    await sub2.send(
                        json.dumps(
                            {"type": "subscribe", "view": "by_region", "last_seq": 4}
                        )
                    )
                    resumed = json.loads(await sub2.recv())
                    assert resumed["type"] == "resumed"
                    assert resumed["from_seq"] == 4 and resumed["to_seq"] == 6
                    m5 = json.loads(await sub2.recv())
                    m6 = json.loads(await sub2.recv())
                    assert m5["seq"] == 5 and m6["seq"] == 6

                # Overflow delta history (>5 writes), then reconnect with stale last_seq=4 -> fresh snapshot!
                for idx in range(7, 14):
                    await writer.send(
                        json.dumps(
                            {
                                "type": "apply",
                                "tx_id": f"t-{idx}",
                                "changes": {"sales": [[["north", 1], 1]]},
                            }
                        )
                    )
                    await writer.recv()

                async with websockets.connect(srv.url) as sub3:
                    await sub3.send(
                        json.dumps(
                            {"type": "subscribe", "view": "by_region", "last_seq": 4}
                        )
                    )
                    fresh = json.loads(await sub3.recv())
                    assert fresh["type"] == "snapshot"
                    assert fresh["seq"] == 13
                    assert zset_from_json(fresh["rows"]) == srv.store.db.view_state(
                        "by_region"
                    )
        finally:
            await srv.stop()

    asyncio.run(_run())


def test_slow_subscriber_is_evicted_without_blocking_writer(tmp_path: Path) -> None:
    async def _run() -> None:
        # Tiny subscriber queue so a non-reading subscriber overflows quickly.
        srv = RippleServer(tmp_path, subscriber_queue_size=2)
        await srv.start()
        try:
            async with websockets.connect(srv.url) as writer:
                await writer.send(
                    json.dumps(
                        {
                            "type": "ddl",
                            "tx_id": "d1",
                            "sql": "CREATE TABLE t (k INTEGER, v INTEGER)",
                        }
                    )
                )
                await writer.recv()
                await writer.send(
                    json.dumps(
                        {
                            "type": "ddl",
                            "tx_id": "d2",
                            "sql": "CREATE LIVE VIEW v AS SELECT k, COUNT(*) AS c FROM t GROUP BY k",
                        }
                    )
                )
                await writer.recv()

                # Connect a slow subscriber and intentionally pause its sender loop
                # to simulate a stalled TCP receiver.
                slow_ws = await websockets.connect(srv.url)
                await slow_ws.send(json.dumps({"type": "subscribe", "view": "v"}))
                snap = json.loads(await slow_ws.recv())
                assert snap["type"] == "snapshot"

                # Simulate a stalled TCP receiver by blocking ws.send() on the
                # slow subscriber's server-side connection.
                stall = asyncio.Event()
                for sub in list(srv._subscribers):
                    if "v" in sub.views:
                        orig_send = sub.ws.send

                        async def _stalled_send(
                            _msg: object, _ev: asyncio.Event = stall, _orig: object = orig_send
                        ) -> None:
                            await _ev.wait()

                        sub.ws.send = _stalled_send  # type: ignore[method-assign]

                # Writer must complete all 10 transactions promptly without blocking.
                for i in range(10):
                    await writer.send(
                        json.dumps(
                            {
                                "type": "apply",
                                "tx_id": f"w-{i}",
                                "changes": {"t": [[[i, i], 1]]},
                            }
                        )
                    )
                    ack = json.loads(await asyncio.wait_for(writer.recv(), timeout=2.0))
                    assert ack["type"] == "ack"

                # The slow subscriber must have been evicted from active subscribers.
                assert all("v" not in s.views for s in srv._subscribers)
                stall.set()
                await slow_ws.close()
        finally:
            await srv.stop()

    asyncio.run(_run())


def test_durable_store_bounds_applied_tx_ids_memory(tmp_path: Path) -> None:
    """Regression test for A-04: _applied_tx_ids must stay bounded in memory & checkpoint."""
    store = DurableStore(tmp_path, checkpoint_interval=100, max_tx_ids=5)
    store.execute_ddl("CREATE TABLE t (id INTEGER)", tx_id="ddl-0")
    for i in range(1, 15):
        store.apply({"t": ZSet({(i,): 1})}, tx_id=f"tx-{i}")

    assert len(store._applied_tx_ids) == 5
    # Most recent 5 tx_ids are retained for deduplication; oldest evicted.
    assert "tx-14" in store._applied_tx_ids
    assert "tx-10" in store._applied_tx_ids
    assert "tx-1" not in store._applied_tx_ids

    store.checkpoint()
    store.close()

    restarted = DurableStore(tmp_path, max_tx_ids=5)
    assert len(restarted._applied_tx_ids) == 5
    res = restarted.apply({"t": ZSet({(14,): 1})}, tx_id="tx-14")
    assert res.duplicate is True
    restarted.close()


def test_ws_auth_token_rejects_unauthorized_and_allows_valid(tmp_path: Path) -> None:
    """Regression test for A-01: engine WebSocket enforces bearer token auth when configured."""

    async def _run() -> None:
        srv = RippleServer(tmp_path, auth_token="secret-engine-token-12345")
        await srv.start()
        try:
            # 1. Missing token -> rejected with 4401
            async with websockets.connect(srv.url) as ws:
                try:
                    await ws.recv()
                    raise AssertionError("Expected unauthorized connection to close")
                except websockets.ConnectionClosed as exc:
                    assert exc.rcvd is not None and exc.rcvd.code == 4401

            # 2. Wrong token -> rejected with 4401
            async with websockets.connect(f"{srv.url}?token=wrong") as ws:
                try:
                    await ws.recv()
                    raise AssertionError("Expected bad token connection to close")
                except websockets.ConnectionClosed as exc:
                    assert exc.rcvd is not None and exc.rcvd.code == 4401

            # 3. Valid Bearer header -> allowed
            async with websockets.connect(
                srv.url,
                additional_headers={"Authorization": "Bearer secret-engine-token-12345"},
            ) as ws:
                await ws.send(json.dumps({"type": "status"}))
                reply = json.loads(await ws.recv())
                assert reply["type"] == "status"
        finally:
            await srv.stop()

    asyncio.run(_run())
