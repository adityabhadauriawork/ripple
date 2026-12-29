# Ripple — Incremental View Maintenance Database (DBSP Z-Sets)

Ripple is an incremental view maintenance database engine built from scratch in
Python 3.12 (standard library only in `ripple/`), paired with a durable
WAL/checkpoint WebSocket server, a Node + Express gateway (MongoDB for users &
saved dashboards), and a React + TypeScript live observability UI.

When base tables change, Ripple processes **only the delta** ($\Delta$) using
DBSP Z-set algebra instead of rerunning queries from scratch.

---

## Architecture

```mermaid
flowchart LR
    UI["React + TypeScript (Vite)\nSQL Editor • Live Tables/Charts • Operator Graph"]
    GW["Node + Express Gateway\nJWT Auth • Saved Dashboards • WS Proxy • Demo Seed"]
    MONGO[("MongoDB\nUsers & Dashboards ONLY")]
    SRV["Durable Ripple Server (Python)\nSingle Serial Writer • WAL (CRC32+fsync) • Atomic Checkpoints"]
    ENG["Ripple Delta Engine (stdlib only)\nZSet • Filter • Project • EquiJoin • GroupBy • SQL Front End"]

    UI <-->|"REST + /ws"| GW
    GW <--> MONGO
    GW <-->|"WebSocket JSON\n(snapshot + numbered deltas)"| SRV
    SRV --> ENG
```

---

## Benchmarks (Milestone 1)

Measured on Windows 11 (Intel 16 logical cores), Python 3.12.4, SQLite 3.45.3
(`:memory:` with B-tree indexes + `ANALYZE`), `time.perf_counter()`, reporting
**median** and **p95** latency (`PYTHONPATH=. .\.venv\Scripts\python.exe bench\run_benchmarks.py`):

| Workload | Rows | Delta | Ripple med | Ripple p95 | SQLite med | SQLite p95 | Speedup |
|---|---:|---:|---:|---:|---:|---:|---:|
| Filter+GroupBy (delta=10) | 10,000 | 10 | 0.087 ms | 0.250 ms | 3.458 ms | 5.011 ms | 39.7x |
| Filter+GroupBy (delta=10) | 100,000 | 10 | 0.102 ms | 0.310 ms | 43.542 ms | 115.619 ms | 425.8x |
| Filter+GroupBy (delta=10) | 1,000,000 | 10 | 0.096 ms | 0.100 ms | 351.987 ms | 514.392 ms | 3,655.1x |
| Join+GroupBy (delta=10) | 10,000 | 10 | 0.178 ms | 0.196 ms | 11.156 ms | 11.790 ms | 62.5x |
| Join+GroupBy (delta=10) | 100,000 | 10 | 0.201 ms | 0.327 ms | 142.415 ms | 147.382 ms | 707.8x |
| Join+GroupBy (delta=10) | 1,000,000 | 10 | 0.223 ms | 0.235 ms | 1,976.205 ms | 2,054.670 ms | 8,865.9x |
| Bulk load 100% (Filter+GroupBy) | 100,000 | 100,000 | 154.157 ms | 156.427 ms | 235.659 ms | 236.881 ms | 1.5x |
| **50% churn query vs delta (Ripple slower)** | **100,000** | **50,000** | **110.476 ms** | **112.476 ms** | **32.297 ms** | **32.742 ms** | **0.3x** |

---

## Limits & Non-Goals (Current Milestones)

- **Values**: Non-null `INTEGER` and `TEXT` only (money stored as integer cents).
  No `NULL`s, no floats.
- **SQL subset**: `CREATE TABLE`, `CREATE LIVE VIEW`, `SELECT` columns /
  `COUNT(*)` / `SUM(col)`, `FROM` with optional `INNER` equi-joins, `WHERE`
  comparisons joined by `AND`, `GROUP BY`. Outer joins, `OR`, `DISTINCT`,
  `HAVING`, `ORDER BY`, `LIMIT`, and subqueries are explicitly rejected with
  clear errors.
- **When Ripple is slower**: High-churn batches (mutating ~50% of a table in
  one step) lose to C-level indexed scans in SQLite.
- **Single-node serial writer**: Sharding, recursive queries, failure
  simulators, and learned optimizers are intentionally deferred.

---

## Quick Demo Steps

### Option A — One-command Docker Compose
```bash
docker compose up --build
```
Then open `http://localhost:5173`, click **Start Fraud Demo**, and watch
`fraud_alerts` and `region_revenue` update incrementally in real time alongside
the operator graph and measured latency panel.

### Option B — Local Development (without Docker)
```bash
# Terminal 1: Durable Python Ripple server
.\.venv\Scripts\python.exe -m server.ws_server --host 127.0.0.1 --port 8765

# Terminal 2: Node + Express gateway (uses in-memory auth store if MONGODB_URI unset)
cd gateway && npm install && npm start

# Terminal 3: React + TypeScript Vite UI
cd web && npm install && npm run dev
```

---

## Running All Tests

```bash
# Python engine + SQL fuzzer + WAL/checkpoint + WebSocket + hard-kill crash tests
.\.venv\Scripts\python.exe -m pytest

# Gateway auth & dashboard tests
cd gateway && npm test

# Frontend TypeScript type-check & production build
cd web && npm run build
```
