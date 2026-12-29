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

| Workload | Rows | Delta | Ripple med | Ripple p95 | SQLite med | SQLite p95 | Speedup | Ripple Heap | Process RSS |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Filter+GroupBy (delta=10) | 10,000 | 10 | 0.139 ms | 0.220 ms | 4.834 ms | 5.264 ms | 34.9x | 0.10 MB | 27.2 MB |
| Filter+GroupBy (delta=10) | 100,000 | 10 | 0.127 ms | 0.232 ms | 58.292 ms | 90.100 ms | 460.6x | 0.10 MB | 47.1 MB |
| Filter+GroupBy (delta=10) | 1,000,000 | 10 | 0.094 ms | 0.099 ms | 691.141 ms | 713.473 ms | 7,329.2x | 0.10 MB | 243.8 MB |
| Join+GroupBy (delta=10) | 10,000 | 10 | 0.191 ms | 0.227 ms | 11.900 ms | 100.189 ms | 62.4x | 1.08 MB | 46.4 MB |
| Join+GroupBy (delta=10) | 100,000 | 10 | 0.205 ms | 0.264 ms | 296.027 ms | 334.649 ms | 1,440.5x | 7.44 MB | 64.4 MB |
| Join+GroupBy (delta=10) | 1,000,000 | 10 | 0.327 ms | 0.438 ms | 4,802.327 ms | 5,139.583 ms | 14,663.6x | 75.66 MB | 388.4 MB |
| Bulk load 100% (Filter+GroupBy) | 100,000 | 100,000 | 228.178 ms | 259.675 ms | 352.470 ms | 365.333 ms | 1.5x | 8.75 MB | 85.5 MB |
| **50% churn query vs delta (Ripple slower)** | **100,000** | **50,000** | **538.131 ms** | **3,752.450 ms** | **137.009 ms** | **309.657 ms** | **0.3x** | **8.75 MB** | **66.2 MB** |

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

## Quick Setup & Demo Steps

### Prerequisites
- Python 3.12+
- Node.js 22+ & npm
- Optional: Docker Desktop (for one-command `docker compose`) or local MongoDB 7+

### Option A — One-command Docker Compose
```bash
cp .env.example .env
# Edit .env and set strong random JWT_SECRET and RIPPLE_AUTH_TOKEN (>= 16 chars)
docker compose up --build
```
Then open `http://localhost:5173`, register/log in, click **Start Fraud Demo**,
and watch `fraud_alerts` and `region_revenue` update incrementally in real time
alongside the operator graph and measured latency panel.

### Option B — Fresh Clone Local Development (without Docker)
```powershell
# 1. Create Python virtual environment and install pinned dependencies
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install pytest==9.2.0 hypothesis==6.179.0 websockets==17.4

# 2. Terminal 1: Start durable Python Ripple server (with bearer auth token)
$env:RIPPLE_AUTH_TOKEN = "local-dev-engine-token-123456"
.\.venv\Scripts\python.exe -m server.ws_server --host 127.0.0.1 --port 8765

# 3. Terminal 2: Start Node + Express gateway
cd gateway
npm install
$env:JWT_SECRET = "local-dev-jwt-secret-123456"
$env:RIPPLE_AUTH_TOKEN = "local-dev-engine-token-123456"
$env:ALLOW_MEMORY_STORE = "1"   # Or set MONGODB_URI="mongodb://127.0.0.1:27017/ripple"
npm start

# 4. Terminal 3: Start React + TypeScript Vite UI
cd web
npm install
npm run dev
```

---

## Running All Tests

```powershell
# Python engine + SQL fuzzer + WAL/checkpoint + WebSocket + hard-kill crash tests
.\.venv\Scripts\python.exe -m pytest

# Gateway auth & dashboard tests
cd gateway; npm test

# Frontend TypeScript type-check & production build
cd web; npm run build

# Benchmarks (10k, 100k, 1M rows + memory usage)
$env:PYTHONPATH = "."; .\.venv\Scripts\python.exe bench\run_benchmarks.py
```
