"""Milestone 3 Stage 4: hard-kill (kill -9 / TerminateProcess) crash tests vs SQLite."""

from __future__ import annotations

import asyncio
import json
import os
import random
import socket
import subprocess
import sys
import time
from pathlib import Path

import websockets

from ripple import ZSet
from server.store import zset_from_json, zset_to_json
from tests.oracle import SQLiteOracle, TableSpec

REGIONS = ("east", "west", "north", "south")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _spawn_server(data_dir: Path, port: int, checkpoint_interval: int = 7) -> subprocess.Popen[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "server.ws_server",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--data-dir",
            str(data_dir),
            "--checkpoint-interval",
            str(checkpoint_interval),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )


async def _wait_for_server(url: str, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            async with websockets.connect(url):
                return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            await asyncio.sleep(0.05)
    raise RuntimeError(f"Server at {url} did not start within {timeout}s: {last_err}")


def test_random_hard_kill_crash_recovery_matches_sqlite(tmp_path: Path) -> None:
    """Repeatedly hard-kill (kill -9 / proc.kill) the server across checkpoints & WAL
    writes, restart it, verify every acknowledged tx survives, retries are idempotent,
    and the recovered live view equals SQLite's full query result."""

    async def _run() -> None:
        rng = random.Random(2026)
        specs = [
            TableSpec("customers", (("id", "INTEGER"), ("region", "TEXT"))),
            TableSpec("orders", (("id", "INTEGER"), ("cust_id", "INTEGER"), ("cents", "INTEGER"))),
        ]
        view_sql = (
            "SELECT c.region, COUNT(*) AS cnt, SUM(o.cents) AS total "
            "FROM orders o INNER JOIN customers c ON o.cust_id = c.id "
            "WHERE o.cents > 0 GROUP BY c.region"
        )

        live_orders: list[tuple[int, int, int]] = []
        next_order_id = 1
        tx_counter = 0
        last_acked_tx: tuple[str, dict[str, list[list[object]]]] | None = None
        last_acked_seq = 0

        with SQLiteOracle(specs) as oracle:
            port = _find_free_port()
            url = f"ws://127.0.0.1:{port}"
            proc = _spawn_server(tmp_path, port, checkpoint_interval=7)
            try:
                await _wait_for_server(url)

                # Initial DDL + seed customers
                async with websockets.connect(url) as ws:
                    for sql in [
                        "CREATE TABLE customers (id INTEGER, region TEXT)",
                        "CREATE TABLE orders (id INTEGER, cust_id INTEGER, cents INTEGER)",
                        f"CREATE LIVE VIEW region_totals AS {view_sql}",
                    ]:
                        tx_counter += 1
                        await ws.send(
                            json.dumps({"type": "ddl", "tx_id": f"ddl-{tx_counter}", "sql": sql})
                        )
                        ack = json.loads(await ws.recv())
                        assert ack["type"] == "ack"
                        last_acked_seq = ack["seq"]

                    cust_delta = ZSet.from_rows(
                        [(cid, REGIONS[cid % len(REGIONS)]) for cid in range(1, 6)]
                    )
                    tx_counter += 1
                    await ws.send(
                        json.dumps(
                            {
                                "type": "apply",
                                "tx_id": f"tx-{tx_counter}",
                                "changes": {"customers": zset_to_json(cust_delta)},
                            }
                        )
                    )
                    ack = json.loads(await ws.recv())
                    assert ack["type"] == "ack"
                    last_acked_seq = ack["seq"]
                    oracle.apply_delta("customers", cust_delta)

                # 4 crash-and-restart cycles with random batch counts (crossing checkpoints)
                for cycle in range(4):
                    num_txs = rng.randint(5, 11)
                    async with websockets.connect(url) as ws:
                        for _ in range(num_txs):
                            inserts: list[tuple[int, int, int]] = []
                            deletes: list[tuple[int, int, int]] = []
                            for _ in range(rng.randint(1, 4)):
                                if live_orders and rng.random() < 0.35:
                                    idx = rng.randrange(len(live_orders))
                                    deletes.append(live_orders.pop(idx))
                                else:
                                    row = (
                                        next_order_id,
                                        rng.randint(1, 5),
                                        rng.randint(-50, 500),
                                    )
                                    next_order_id += 1
                                    inserts.append(row)
                                    live_orders.append(row)

                            delta = ZSet.from_batch(inserts=inserts, deletes=deletes)
                            tx_counter += 1
                            tx_id = f"tx-{tx_counter}"
                            changes_payload = {"orders": zset_to_json(delta)}
                            await ws.send(
                                json.dumps(
                                    {
                                        "type": "apply",
                                        "tx_id": tx_id,
                                        "changes": changes_payload,
                                    }
                                )
                            )
                            ack = json.loads(await ws.recv())
                            assert ack["type"] == "ack" and not ack["duplicate"]
                            last_acked_seq = ack["seq"]
                            last_acked_tx = (tx_id, changes_payload)
                            oracle.apply_delta("orders", delta)

                    # Hard kill (SIGKILL / TerminateProcess) — no graceful shutdown!
                    proc.kill()
                    proc.wait(timeout=5)

                    # Restart server on the exact same data_dir.
                    port = _find_free_port()
                    url = f"ws://127.0.0.1:{port}"
                    proc = _spawn_server(tmp_path, port, checkpoint_interval=7)
                    await _wait_for_server(url)

                    async with websockets.connect(url) as ws:
                        # Retry last acknowledged tx_id -> must be deduplicated!
                        assert last_acked_tx is not None
                        retry_id, retry_changes = last_acked_tx
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "apply",
                                    "tx_id": retry_id,
                                    "changes": retry_changes,
                                }
                            )
                        )
                        retry_ack = json.loads(await ws.recv())
                        assert retry_ack["type"] == "ack"
                        assert retry_ack["duplicate"] is True
                        assert retry_ack["seq"] == last_acked_seq

                        # Subscribe and compare recovered live view snapshot to SQLite!
                        await ws.send(
                            json.dumps({"type": "subscribe", "view": "region_totals"})
                        )
                        snap = json.loads(await ws.recv())
                        assert snap["type"] == "snapshot"
                        assert snap["seq"] == last_acked_seq
                        recovered = zset_from_json(snap["rows"])
                        oracle.assert_matches(recovered, view_sql)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)

    asyncio.run(_run())
