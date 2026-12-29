"""Seeded order generator and fraud-alert live view setup for the Ripple demo."""

from __future__ import annotations

import asyncio
import json
import random
from typing import Any

import websockets

REGIONS = ("north", "south", "east", "west")
MERCHANTS = ("acme_cloud", "hyper_pay", "nova_air", "lux_watch", "fast_wire")

DEMO_DDLS = (
    "CREATE TABLE accounts (id INTEGER, region TEXT, risk_tier TEXT)",
    "CREATE TABLE orders (id INTEGER, acct_id INTEGER, cents INTEGER, merchant TEXT)",
    (
        "CREATE LIVE VIEW region_revenue AS "
        "SELECT a.region, COUNT(*) AS order_cnt, SUM(o.cents) AS total_cents "
        "FROM orders o INNER JOIN accounts a ON o.acct_id = a.id "
        "GROUP BY a.region"
    ),
    (
        "CREATE LIVE VIEW fraud_alerts AS "
        "SELECT a.id AS acct_id, a.region, COUNT(*) AS flagged_cnt, SUM(o.cents) AS flagged_cents "
        "FROM orders o INNER JOIN accounts a ON o.acct_id = a.id "
        "WHERE o.cents >= 50000 AND a.risk_tier = 'high' "
        "GROUP BY a.id, a.region"
    ),
)


async def run_demo_generator(
    ws_url: str,
    *,
    seed: int = 42,
    interval_sec: float = 0.5,
    max_batches: int | None = None,
) -> None:
    """Seed accounts + views, then stream deterministic order batches."""
    rng = random.Random(seed)
    async with websockets.connect(ws_url) as ws:
        for idx, sql in enumerate(DEMO_DDLS, start=1):
            await ws.send(
                json.dumps({"type": "ddl", "tx_id": f"demo-ddl-{idx}", "sql": sql})
            )
            await ws.recv()

        # Seed 20 accounts (5 high-risk)
        accounts = [
            [aid, REGIONS[aid % len(REGIONS)], "high" if aid % 4 == 0 else "normal"]
            for aid in range(1, 21)
        ]
        await ws.send(
            json.dumps(
                {
                    "type": "apply",
                    "tx_id": "demo-seed-accounts",
                    "changes": {"accounts": [[row, 1] for row in accounts]},
                }
            )
        )
        await ws.recv()

        # Seed initial baseline orders including guaranteed high-risk fraud alerts.
        await ws.send(
            json.dumps(
                {
                    "type": "apply",
                    "tx_id": "demo-seed-orders",
                    "changes": {
                        "orders": [
                            [[900_001, 4, 75_000, "lux_watch"], 1],
                            [[900_002, 8, 92_000, "fast_wire"], 1],
                            [[900_003, 1, 2_400, "acme_cloud"], 1],
                        ]
                    },
                }
            )
        )
        await ws.recv()

        order_id = 1
        batch_num = 0
        while max_batches is None or batch_num < max_batches:
            batch_num += 1
            entries: list[list[Any]] = []
            for i in range(5):
                # Guarantee at least one live fraud-alert order per batch.
                force_fraud = i == 0
                acct_id = 4 * (1 + (batch_num % 5)) if force_fraud else rng.randint(1, 20)
                cents = (
                    rng.randint(55_000, 150_000)
                    if (force_fraud or rng.random() < 0.25)
                    else rng.randint(500, 15_000)
                )
                merchant = rng.choice(MERCHANTS)
                entries.append([[order_id, acct_id, cents, merchant], 1])
                order_id += 1

            await ws.send(
                json.dumps(
                    {
                        "type": "apply",
                        "tx_id": f"demo-order-batch-{seed}-{batch_num}",
                        "changes": {"orders": entries},
                    }
                )
            )
            await ws.recv()
            await asyncio.sleep(interval_sec)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Seeded Ripple order/fraud demo generator.")
    parser.add_argument("--ws-url", default="ws://127.0.0.1:8765")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--interval", type=float, default=0.5)
    args = parser.parse_args()
    asyncio.run(run_demo_generator(args.ws_url, seed=args.seed, interval_sec=args.interval))
