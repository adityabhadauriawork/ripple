"""Milestone 1 benchmarks: Ripple incremental maintenance vs. indexed SQLite full recomputation.

Reports median and p95 latency (ms) across 10k, 100k, and 1M rows, including
workloads where Ripple is slower than SQLite.
"""

from __future__ import annotations

import asyncio
import ctypes
import gc
import json
import os
import platform
import random
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
import tracemalloc
from dataclasses import dataclass
from pathlib import Path

import websockets

from ripple import Accumulator, Count, EquiJoin, Filter, GroupBy, Sum, ZSet
from server.store import zset_to_json
from server.ws_server import RippleServer

REGIONS = ("north", "south", "east", "west", "central")


def _process_rss_mb() -> float:
    """Return current process resident set size (RSS) in MiB."""
    if os.name == "nt":
        class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = _PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        get_proc = ctypes.windll.kernel32.GetCurrentProcess
        get_proc.restype = ctypes.c_void_p
        get_mem = ctypes.windll.psapi.GetProcessMemoryInfo
        get_mem.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        get_mem.restype = ctypes.c_int
        if get_mem(get_proc(), ctypes.byref(counters), counters.cb):
            return counters.WorkingSetSize / (1024.0 * 1024.0)
        return 0.0
    import resource

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return (rss / (1024.0 * 1024.0)) if sys.platform == "darwin" else (rss / 1024.0)


@dataclass(frozen=True)
class BenchResult:
    workload: str
    rows: int
    delta_size: int
    ripple_median_ms: float
    ripple_p95_ms: float
    sqlite_median_ms: float
    sqlite_p95_ms: float
    ripple_mem_mb: float
    process_rss_mb: float

    @property
    def speedup(self) -> float:
        if self.ripple_median_ms <= 0:
            return float("inf")
        return self.sqlite_median_ms / self.ripple_median_ms


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((pct / 100.0) * (len(ordered) - 1))))
    return ordered[idx]


def _stats_ms(samples_sec: list[float]) -> tuple[float, float]:
    ms = [s * 1000.0 for s in samples_sec]
    return statistics.median(ms), _percentile(ms, 95.0)


def _generate_orders(n: int, seed: int = 42) -> list[tuple[int, int, str, int]]:
    rng = random.Random(seed)
    num_customers = max(100, n // 10)
    return [
        (i, rng.randrange(num_customers), REGIONS[i % len(REGIONS)], rng.randint(100, 10_000))
        for i in range(n)
    ]


def bench_filter_groupby(n_rows: int, delta_size: int, iterations: int) -> BenchResult:
    """Filter (cents >= 5000) -> GroupBy(region, COUNT(*), SUM(cents))."""
    orders = _generate_orders(n_rows, seed=100 + n_rows)

    # Set up indexed SQLite
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY, cust_id INTEGER NOT NULL, "
        "region TEXT NOT NULL, cents INTEGER NOT NULL)"
    )
    conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", orders)
    conn.execute("CREATE INDEX idx_orders_cents_region ON orders(cents, region)")
    conn.execute("ANALYZE")
    conn.commit()

    # Set up Ripple and measure Python heap retained by Ripple operators
    gc.collect()
    tracemalloc.start()
    flt = Filter(lambda r: int(r[3]) >= 5000)
    gb = GroupBy(key_cols=2, aggregates=(Count(), Sum(3)))
    acc = Accumulator()
    init_delta = ZSet.from_rows(orders)
    acc.step(gb.step(flt.step(init_delta)))
    del init_delta
    cur_bytes, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    ripple_mem_mb = cur_bytes / (1024.0 * 1024.0)
    rss_mb = _process_rss_mb()

    query = (
        "SELECT region, COUNT(*), SUM(cents) FROM orders "
        "WHERE cents >= 5000 GROUP BY region"
    )

    ripple_times: list[float] = []
    sqlite_times: list[float] = []

    rng = random.Random(999)
    next_id = n_rows

    # Warmup + measured iterations
    warmup = 2
    for it in range(warmup + iterations):
        # Build a mixed update/insert batch of size `delta_size`.
        new_rows: list[tuple[int, int, str, int]] = []
        old_rows: list[tuple[int, int, str, int]] = []
        for _ in range(delta_size):
            idx = rng.randrange(n_rows)
            old_r = orders[idx]
            new_r = (old_r[0], old_r[1], REGIONS[(idx + it) % len(REGIONS)], rng.randint(100, 10_000))
            old_rows.append(old_r)
            new_rows.append(new_r)
            orders[idx] = new_r
            next_id += 1

        delta = ZSet.from_batch(updates=list(zip(old_rows, new_rows, strict=True)))

        t0 = time.perf_counter()
        acc.step(gb.step(flt.step(delta)))
        t1 = time.perf_counter()

        t2 = time.perf_counter()
        with conn:
            conn.executemany(
                "UPDATE orders SET region = ?, cents = ? WHERE id = ?",
                [(r[2], r[3], r[0]) for r in new_rows],
            )
        _ = conn.execute(query).fetchall()
        t3 = time.perf_counter()

        if it >= warmup:
            ripple_times.append(t1 - t0)
            sqlite_times.append(t3 - t2)

    conn.close()
    r_med, r_p95 = _stats_ms(ripple_times)
    s_med, s_p95 = _stats_ms(sqlite_times)
    return BenchResult(
        workload=f"Filter+GroupBy (delta={delta_size})",
        rows=n_rows,
        delta_size=delta_size,
        ripple_median_ms=r_med,
        ripple_p95_ms=r_p95,
        sqlite_median_ms=s_med,
        sqlite_p95_ms=s_p95,
        ripple_mem_mb=ripple_mem_mb,
        process_rss_mb=rss_mb,
    )


def bench_join_groupby(n_rows: int, delta_size: int, iterations: int) -> BenchResult:
    """EquiJoin(orders, customers) -> GroupBy(region, COUNT(*), SUM(cents))."""
    num_customers = max(100, n_rows // 10)
    customers = [(c, REGIONS[c % len(REGIONS)]) for c in range(num_customers)]
    rng = random.Random(200 + n_rows)
    orders = [(i, rng.randrange(num_customers), rng.randint(100, 10_000)) for i in range(n_rows)]

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, region TEXT NOT NULL)")
    conn.execute(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY, cust_id INTEGER NOT NULL, cents INTEGER NOT NULL)"
    )
    conn.executemany("INSERT INTO customers VALUES (?, ?)", customers)
    conn.executemany("INSERT INTO orders VALUES (?, ?, ?)", orders)
    conn.execute("CREATE INDEX idx_orders_cust_id ON orders(cust_id)")
    conn.execute("ANALYZE")
    conn.commit()

    gc.collect()
    tracemalloc.start()
    join = EquiJoin.on_columns(1, 0)
    gb = GroupBy(key_cols=4, aggregates=(Count(), Sum(2)))
    acc = Accumulator()
    acc.step(gb.step(join.step(ZSet.from_rows(orders), ZSet.from_rows(customers))))
    cur_bytes, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    ripple_mem_mb = cur_bytes / (1024.0 * 1024.0)
    rss_mb = _process_rss_mb()

    query = (
        "SELECT c.region, COUNT(*), SUM(o.cents) "
        "FROM orders o INNER JOIN customers c ON o.cust_id = c.id "
        "GROUP BY c.region"
    )

    ripple_times: list[float] = []
    sqlite_times: list[float] = []
    warmup = 2

    for it in range(warmup + iterations):
        old_rows: list[tuple[int, int, int]] = []
        new_rows: list[tuple[int, int, int]] = []
        for _ in range(delta_size):
            idx = rng.randrange(n_rows)
            old_r = orders[idx]
            new_r = (old_r[0], rng.randrange(num_customers), rng.randint(100, 10_000))
            old_rows.append(old_r)
            new_rows.append(new_r)
            orders[idx] = new_r

        delta_o = ZSet.from_batch(updates=list(zip(old_rows, new_rows, strict=True)))

        t0 = time.perf_counter()
        acc.step(gb.step(join.step(delta_o, ZSet.empty())))
        t1 = time.perf_counter()

        t2 = time.perf_counter()
        with conn:
            conn.executemany(
                "UPDATE orders SET cust_id = ?, cents = ? WHERE id = ?",
                [(r[1], r[2], r[0]) for r in new_rows],
            )
        _ = conn.execute(query).fetchall()
        t3 = time.perf_counter()

        if it >= warmup:
            ripple_times.append(t1 - t0)
            sqlite_times.append(t3 - t2)

    conn.close()
    r_med, r_p95 = _stats_ms(ripple_times)
    s_med, s_p95 = _stats_ms(sqlite_times)
    return BenchResult(
        workload=f"Join+GroupBy (delta={delta_size})",
        rows=n_rows,
        delta_size=delta_size,
        ripple_median_ms=r_med,
        ripple_p95_ms=r_p95,
        sqlite_median_ms=s_med,
        sqlite_p95_ms=s_p95,
        ripple_mem_mb=ripple_mem_mb,
        process_rss_mb=rss_mb,
    )


def bench_bulk_load_slower(n_rows: int, iterations: int) -> BenchResult:
    """Case where Ripple is SLOWER: initial bulk load of the entire table at once."""
    orders = _generate_orders(n_rows, seed=300 + n_rows)
    query = (
        "SELECT region, COUNT(*), SUM(cents) FROM orders "
        "WHERE cents >= 5000 GROUP BY region"
    )

    ripple_times: list[float] = []
    sqlite_times: list[float] = []

    for _ in range(iterations):
        t0 = time.perf_counter()
        flt = Filter(lambda r: int(r[3]) >= 5000)
        gb = GroupBy(key_cols=2, aggregates=(Count(), Sum(3)))
        acc = Accumulator()
        acc.step(gb.step(flt.step(ZSet.from_rows(orders))))
        t1 = time.perf_counter()

        conn = sqlite3.connect(":memory:")
        t2 = time.perf_counter()
        conn.execute(
            "CREATE TABLE orders (id INTEGER PRIMARY KEY, cust_id INTEGER NOT NULL, "
            "region TEXT NOT NULL, cents INTEGER NOT NULL)"
        )
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", orders)
        _ = conn.execute(query).fetchall()
        t3 = time.perf_counter()
        conn.close()

        ripple_times.append(t1 - t0)
        sqlite_times.append(t3 - t2)

    gc.collect()
    tracemalloc.start()
    flt_m = Filter(lambda r: int(r[3]) >= 5000)
    gb_m = GroupBy(key_cols=2, aggregates=(Count(), Sum(3)))
    acc_m = Accumulator()
    acc_m.step(gb_m.step(flt_m.step(ZSet.from_rows(orders))))
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    ripple_mem_mb = peak_bytes / (1024.0 * 1024.0)
    rss_mb = _process_rss_mb()

    r_med, r_p95 = _stats_ms(ripple_times)
    s_med, s_p95 = _stats_ms(sqlite_times)
    return BenchResult(
        workload="Bulk load 100% (Filter+GroupBy)",
        rows=n_rows,
        delta_size=n_rows,
        ripple_median_ms=r_med,
        ripple_p95_ms=r_p95,
        sqlite_median_ms=s_med,
        sqlite_p95_ms=s_p95,
        ripple_mem_mb=ripple_mem_mb,
        process_rss_mb=rss_mb,
    )


def bench_high_churn_slower(n_rows: int, churn_frac: float, iterations: int) -> BenchResult:
    """Case where Ripple is SLOWER: 50% of table mutated in a single batch."""
    delta_size = int(n_rows * churn_frac)
    orders = _generate_orders(n_rows, seed=400 + n_rows)

    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY, cust_id INTEGER NOT NULL, "
        "region TEXT NOT NULL, cents INTEGER NOT NULL)"
    )
    conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", orders)
    conn.execute("CREATE INDEX idx_orders_cents_region ON orders(cents, region)")
    conn.execute("ANALYZE")
    conn.commit()

    gc.collect()
    tracemalloc.start()
    flt = Filter(lambda r: int(r[3]) >= 5000)
    gb = GroupBy(key_cols=2, aggregates=(Count(), Sum(3)))
    acc = Accumulator()
    acc.step(gb.step(flt.step(ZSet.from_rows(orders))))
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    ripple_mem_mb = peak_bytes / (1024.0 * 1024.0)
    rss_mb = _process_rss_mb()

    query = (
        "SELECT region, COUNT(*), SUM(cents) FROM orders "
        "WHERE cents >= 5000 GROUP BY region"
    )

    ripple_times: list[float] = []
    sqlite_times: list[float] = []
    rng = random.Random(777)

    for it in range(1 + iterations):
        old_rows = orders[:delta_size]
        new_rows = [
            (r[0], r[1], REGIONS[(r[0] + it + 1) % len(REGIONS)], rng.randint(100, 10_000))
            for r in old_rows
        ]
        orders[:delta_size] = new_rows
        delta = ZSet.from_batch(updates=list(zip(old_rows, new_rows, strict=True)))

        t0 = time.perf_counter()
        acc.step(gb.step(flt.step(delta)))
        t1 = time.perf_counter()

        # SQLite: measure full recomputation query after applying the batch.
        with conn:
            conn.executemany(
                "UPDATE orders SET region = ?, cents = ? WHERE id = ?",
                [(r[2], r[3], r[0]) for r in new_rows],
            )
        t2 = time.perf_counter()
        _ = conn.execute(query).fetchall()
        t3 = time.perf_counter()

        if it >= 1:
            ripple_times.append(t1 - t0)
            sqlite_times.append(t3 - t2)

    conn.close()
    r_med, r_p95 = _stats_ms(ripple_times)
    s_med, s_p95 = _stats_ms(sqlite_times)
    return BenchResult(
        workload=f"50% churn query vs delta (Ripple slower)",
        rows=n_rows,
        delta_size=delta_size,
        ripple_median_ms=r_med,
        ripple_p95_ms=r_p95,
        sqlite_median_ms=s_med,
        sqlite_p95_ms=s_p95,
        ripple_mem_mb=ripple_mem_mb,
        process_rss_mb=rss_mb,
    )


@dataclass(frozen=True)
class E2EBenchResult:
    rows: int
    delta_size: int
    e2e_median_ms: float
    e2e_p95_ms: float
    ack_median_ms: float


def bench_e2e_wal_ws(n_rows: int, delta_size: int, iterations: int) -> E2EBenchResult:
    """Measure true end-to-end latency: client WS apply -> WAL fsync -> view step -> subscriber WS delta."""

    async def _run() -> E2EBenchResult:
        tmp = Path(tempfile.mkdtemp(prefix=f"ripple_bench_e2e_{n_rows}_"))
        orders = _generate_orders(n_rows, seed=500 + n_rows)
        srv = RippleServer(tmp, checkpoint_interval=10_000)
        await srv.start()
        try:
            srv.store.execute_ddl(
                "CREATE TABLE orders (id INTEGER, cust_id INTEGER, region TEXT, cents INTEGER)",
                tx_id="bench-ddl-1",
            )
            srv.store.execute_ddl(
                "CREATE LIVE VIEW region_stats AS "
                "SELECT region, COUNT(*) AS cnt, SUM(cents) AS total "
                "FROM orders WHERE cents >= 5000 GROUP BY region",
                tx_id="bench-ddl-2",
            )
            # Load initial table state into the engine before timing incremental E2E writes.
            srv.store.db.apply({"orders": ZSet.from_rows(orders)})

            ack_times: list[float] = []
            e2e_times: list[float] = []
            rng = random.Random(1234)
            warmup = 2

            async with (
                websockets.connect(srv.url) as writer,
                websockets.connect(srv.url) as subscriber,
            ):
                await subscriber.send(
                    json.dumps({"type": "subscribe", "view": "region_stats"})
                )
                snap = json.loads(await subscriber.recv())
                assert snap["type"] == "snapshot"

                for it in range(warmup + iterations):
                    old_rows = []
                    new_rows = []
                    for j in range(delta_size):
                        idx = rng.randrange(n_rows)
                        old_r = orders[idx]
                        # Guarantee at least one row crosses >= 5000 so a live delta is emitted.
                        cents = 7500 + it * 10 + j if j == 0 else rng.randint(100, 10_000)
                        new_r = (old_r[0], old_r[1], REGIONS[(idx + it + 1) % len(REGIONS)], cents)
                        old_rows.append(old_r)
                        new_rows.append(new_r)
                        orders[idx] = new_r

                    delta = ZSet.from_batch(
                        updates=list(zip(old_rows, new_rows, strict=True))
                    )
                    msg = json.dumps(
                        {
                            "type": "apply",
                            "tx_id": f"e2e-{n_rows}-{it}",
                            "changes": {"orders": zset_to_json(delta)},
                        }
                    )

                    t0 = time.perf_counter()
                    await writer.send(msg)
                    ack_raw = await writer.recv()
                    t_ack = time.perf_counter()
                    delta_raw = await subscriber.recv()
                    t_e2e = time.perf_counter()

                    ack_obj = json.loads(ack_raw)
                    delta_obj = json.loads(delta_raw)
                    assert ack_obj["type"] == "ack"
                    assert delta_obj["type"] == "delta"

                    if it >= warmup:
                        ack_times.append(t_ack - t0)
                        e2e_times.append(t_e2e - t0)

            e2e_med, e2e_p95 = _stats_ms(e2e_times)
            ack_med, _ = _stats_ms(ack_times)
            return E2EBenchResult(
                rows=n_rows,
                delta_size=delta_size,
                e2e_median_ms=e2e_med,
                e2e_p95_ms=e2e_p95,
                ack_median_ms=ack_med,
            )
        finally:
            await srv.stop()
            shutil.rmtree(tmp, ignore_errors=True)

    return asyncio.run(_run())


def main() -> None:
    print("=== Ripple Benchmark Suite (Engine vs. Indexed SQLite + E2E WAL/WS) ===")
    print(f"OS:       {platform.platform()}")
    print(f"CPU:      {platform.processor()} ({os.cpu_count()} logical cores)")
    print(f"Python:   {sys.version.split()[0]}")
    print(f"SQLite:   {sqlite3.sqlite_version}")
    print("Method:   time.perf_counter(), in-memory SQLite with B-tree indexes + ANALYZE,")
    print("          2 warmup iterations (1 for heavy churn), reporting median & p95 in ms.")
    print("Included: Small-delta Ripple = in-memory operator step(delta); SQLite = UPDATE + full query.")
    print("          50% churn Ripple = operator step(delta); SQLite = full query only (UPDATE excluded).")
    print("          E2E WAL+WS = client WS send -> WAL append+fsync -> view step -> subscriber WS delta.\n")

    results: list[BenchResult] = []

    # Small delta (10 rows) across 10k, 100k, 1M rows
    for n, iters in [(10_000, 15), (100_000, 10), (1_000_000, 5)]:
        results.append(bench_filter_groupby(n, delta_size=10, iterations=iters))

    for n, iters in [(10_000, 15), (100_000, 7), (1_000_000, 3)]:
        results.append(bench_join_groupby(n, delta_size=10, iterations=iters))

    # Cases where Ripple is slower than SQLite
    results.append(bench_bulk_load_slower(100_000, iterations=5))
    results.append(bench_high_churn_slower(100_000, churn_frac=0.5, iterations=5))

    header = (
        f"{'Workload':<42} {'Rows':>10} {'Delta':>8} "
        f"{'Ripple med':>11} {'Ripple p95':>11} "
        f"{'SQLite med':>11} {'SQLite p95':>11} {'Speedup':>9} "
        f"{'Ripple MB':>10} {'RSS MB':>9}"
    )
    print(header)
    print("-" * len(header))
    for r in results:
        print(
            f"{r.workload:<42} {r.rows:>10,} {r.delta_size:>8,} "
            f"{r.ripple_median_ms:>9.3f}ms {r.ripple_p95_ms:>9.3f}ms "
            f"{r.sqlite_median_ms:>9.3f}ms {r.sqlite_p95_ms:>9.3f}ms "
            f"{r.speedup:>8.1f}x {r.ripple_mem_mb:>8.2f}MB {r.process_rss_mb:>7.1f}MB"
        )

    print("\n=== End-to-End Latency (Client WS Write -> WAL fsync -> Live Subscriber WS Delta) ===")
    e2e_results = [
        bench_e2e_wal_ws(10_000, delta_size=10, iterations=10),
        bench_e2e_wal_ws(100_000, delta_size=10, iterations=10),
        bench_e2e_wal_ws(1_000_000, delta_size=10, iterations=5),
    ]
    e2e_header = (
        f"{'Workload':<42} {'Rows':>10} {'Delta':>8} "
        f"{'Ack med':>11} {'E2E med':>11} {'E2E p95':>11}"
    )
    print(e2e_header)
    print("-" * len(e2e_header))
    for e in e2e_results:
        print(
            f"{'WS apply + WAL fsync + WS delta':<42} {e.rows:>10,} {e.delta_size:>8,} "
            f"{e.ack_median_ms:>9.3f}ms {e.e2e_median_ms:>9.3f}ms {e.e2e_p95_ms:>9.3f}ms"
        )


if __name__ == "__main__":
    main()
