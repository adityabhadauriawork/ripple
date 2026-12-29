"""Milestone 4 + Audit test: verify seeded & live-triggered fraud alerts are never 0."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import websockets

from server.demo_seed import run_demo_generator
from server.ws_server import RippleServer


def test_seeded_demo_generator_populates_revenue_and_fraud_views(tmp_path: Path) -> None:
    async def _run() -> None:
        srv = RippleServer(tmp_path)
        await srv.start()
        try:
            # Phase 1: Seed only (max_batches=0) -> seeded fraud_alerts must already be > 0!
            await run_demo_generator(
                srv.url, seed=42, interval_sec=0.0, max_batches=0
            )
            seeded_alerts = srv.store.db.view_state("fraud_alerts")
            assert len(seeded_alerts) >= 2, f"Expected seeded fraud alerts, got {seeded_alerts}"

            # Phase 2: Subscribe live, then run 1 live batch -> must emit a live fraud_alerts delta!
            async with websockets.connect(srv.url) as sub:
                await sub.send(json.dumps({"type": "subscribe", "view": "fraud_alerts"}))
                snap = json.loads(await sub.recv())
                assert snap["type"] == "snapshot"
                assert len(snap["rows"]) >= 2

                await run_demo_generator(
                    srv.url, seed=42, interval_sec=0.0, max_batches=1
                )
                live_delta = json.loads(await asyncio.wait_for(sub.recv(), timeout=5.0))
                assert live_delta["type"] == "delta"
                assert live_delta["view"] == "fraud_alerts"
                assert len(live_delta["changes"]) >= 1

            assert len(srv.store.db.view_state("region_revenue")) > 0
            assert len(srv.store.db.view_state("fraud_alerts")) >= 2
        finally:
            await srv.stop()

    asyncio.run(_run())
