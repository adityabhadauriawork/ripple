"""Milestone 1 benchmarks: Ripple incremental maintenance vs. indexed SQLite full recomputation.

Reports median and p95 latency (ms) across 10k, 100k, and 1M rows, including
workloads where Ripple is slower than SQLite.
"""

from __future__ import annotations

import os
import platform
import random
import sqlite3
import statistics
import sys
import time
from dataclasses import dataclass

from ripple import Accumulator, Count, EquiJoin, Filter, GroupBy, Sum, ZSet

REGIONS = ("north", "south", "east", "west", "central")


@dataclass(frozen=True)
class BenchResult:
    workload: str
    rows: int
    delta_size: int
    ripple_median_ms: float
    ripple_p95_ms: float
    sqlite_median_ms: float
    sqlite_p95_ms: float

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

    # Set up Ripple
    flt = Filter(lambda r: int(r[3]) >= 5000)
    gb = GroupBy(key_cols=2, aggregates=(Count(), Sum(3)))
    acc = Accumulator()
    init_delta = ZSet.from_rows(orders)
    acc.step(gb.step(flt.step(init_delta)))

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

    join = EquiJoin.on_columns(1, 0)
    gb = GroupBy(key_cols=4, aggregates=(Count(), Sum(2)))
    acc = Accumulator()
    acc.step(gb.step(join.step(ZSet.from_rows(orders), ZSet.from_rows(customers))))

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

    flt = Filter(lambda r: int(r[3]) >= 5000)
    gb = GroupBy(key_cols=2, aggregates=(Count(), Sum(3)))
    acc = Accumulator()
    acc.step(gb.step(flt.step(ZSet.from_rows(orders))))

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
    )


def main() -> None:
    print("=== Ripple Milestone 1 Benchmark Suite ===")
    print(f"OS:       {platform.platform()}")
    print(f"CPU:      {platform.processor()} ({os.cpu_count()} logical cores)")
    print(f"Python:   {sys.version.split()[0]}")
    print(f"SQLite:   {sqlite3.sqlite_version}")
    print("Method:   time.perf_counter(), in-memory SQLite with B-tree indexes + ANALYZE,")
    print("          2 warmup iterations (1 for heavy churn), reporting median & p95 in ms.\n")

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
        f"{'SQLite med':>11} {'SQLite p95':>11} {'Speedup':>9}"
    )
    print(header)
    print("-" * len(header))
    for r in results:
        print(
            f"{r.workload:<42} {r.rows:>10,} {r.delta_size:>8,} "
            f"{r.ripple_median_ms:>9.3f}ms {r.ripple_p95_ms:>9.3f}ms "
            f"{r.sqlite_median_ms:>9.3f}ms {r.sqlite_p95_ms:>9.3f}ms "
            f"{r.speedup:>8.1f}x"
        )


if __name__ == "__main__":
    main()
