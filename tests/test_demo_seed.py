"""Milestone 4 test: verify seeded order generator + fraud_alerts live view end-to-end."""

from __future__ import annotations

import asyncio
from pathlib import Path

from server.demo_seed import run_demo_generator
from server.ws_server import RippleServer


def test_seeded_demo_generator_populates_revenue_and_fraud_views(tmp_path: Path) -> None:
    async def _run() -> None:
        srv = RippleServer(tmp_path)
        await srv.start()
        try:
            await run_demo_generator(
                srv.url, seed=42, interval_sec=0.0, max_batches=10
            )
            assert "accounts" in srv.store.db.table_names
            assert "orders" in srv.store.db.table_names
            assert "region_revenue" in srv.store.db.view_names
            assert "fraud_alerts" in srv.store.db.view_names
            assert len(srv.store.db.view_state("region_revenue")) > 0
            assert len(srv.store.db.view_state("fraud_alerts")) > 0
        finally:
            await srv.stop()

    asyncio.run(_run())
