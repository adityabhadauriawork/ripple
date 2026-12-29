# Ripple — Security, Correctness & Reliability Audit (Milestones 1–4)

Audit conducted against a fresh clone (`C:\dev\RIPPLE_AUDIT_CLONE`), live
end-to-end stack, 10k/100k/1M benchmarks (with memory metrics), 5,000-example
Hypothesis stress tests, and 100-cycle `kill -9` crash tests.

---

## Findings by Severity

### CRITICAL

- **A-01 — Unauthenticated Ripple Engine WebSocket (`server/ws_server.py`)**
  - *Issue*: Any client able to reach port 8765 could execute `ddl`, `apply`,
    `checkpoint`, or `subscribe` with no authentication.
  - *Fix*: Added constant-time bearer token auth (`RIPPLE_AUTH_TOKEN` /
    `--auth-token` / `auth_token`) verified on WebSocket handshake (`Authorization:
    Bearer <token>` or `?token=<token>`), rejecting invalid/missing tokens with
    close code `4401`.
  - *Regression test*: `tests/test_server.py::test_ws_auth_token_rejects_unauthorized_and_allows_valid`.

- **A-02 — Unauthenticated Gateway Mutation & WebSocket Proxy Routes (`gateway/src/app.js`, `gateway/src/index.js`)**
  - *Issue*: `/api/sql`, `/api/apply`, `/api/demo/start`, `/api/demo/stop`, and
    `/ws` had no JWT check.
  - *Fix*: Enforced `requireAuth` (JWT) on `/api/sql`, `/api/apply`,
    `/api/demo/start`, `/api/demo/stop`, and `/ws?token=<jwt>` (closing
    unauthenticated WebSocket upgrades with `4401`). Updated `web/src/App.tsx`
    to send `Authorization: Bearer <token>` and `?token=<jwt>`.
  - *Regression test*: `gateway/test/gateway.test.js` asserts `401` on
    unauthenticated `/api/sql`, `/api/apply`, and `/api/demo/start`.

### HIGH

- **A-03 — Hardcoded JWT Secret in Repo & Insecure Default Fallback (`docker-compose.yml`, `gateway/src/index.js`, `gateway/src/app.js`)**
  - *Issue*: `docker-compose.yml` contained a literal `JWT_SECRET` string, and
    `gateway` defaulted to `"dev-ripple-secret"` when `JWT_SECRET` was unset.
  - *Fix*: Removed literal secrets from `docker-compose.yml` (now requires
    `${JWT_SECRET:?}` and `${RIPPLE_AUTH_TOKEN:?}` via `.env`, documented in
    `.env.example`). `createApp()` and `gateway/src/index.js` now fail fast if
    `jwtSecret` is missing or shorter than 16 chars.
  - *Regression test*: `gateway/test/gateway.test.js` asserts `createApp()`
    throws when `jwtSecret` is missing or weak.

- **A-04 — Unbounded Memory Growth in `DurableStore._applied_tx_ids` (`server/store.py`)**
  - *Issue*: Every committed `tx_id` was stored forever in memory and written
    into every `checkpoint.bin`.
  - *Fix*: Replaced `dict` with bounded `OrderedDict` (`max_tx_ids=10_000`
    default), evicting oldest `tx_id`s once capacity is reached.
  - *Regression test*: `tests/test_server.py::test_durable_store_bounds_applied_tx_ids_memory`.

- **A-05 — Web UI Never Reconnects WebSocket After Engine Restart (`web/src/App.tsx`)**
  - *Issue*: Restarting `ripple-server` closed `/ws` permanently until manual
    browser reload.
  - *Fix*: Added automatic reconnect loop with backoff in `web/src/App.tsx`
    that resumes with `last_seq` (receiving gapless deltas or a fresh snapshot).

- **A-06 — Overlapping Async Ticks in Gateway Demo Generator (`gateway/src/app.js`)**
  - *Issue*: `setInterval(async () => ...)` could overlap if `rippleRpc` took
    longer than the interval, causing race conditions on `demoOrderId`.
  - *Fix*: Replaced `setInterval` with non-overlapping guarded `setTimeout`
    scheduling the next tick only after the current batch finishes.

### MEDIUM

- **A-07 — Fresh Clone Fails Following `README.md`**
  - *Issue*: `README.md` referenced `.\.venv\Scripts\python.exe` without steps
    to create `.venv`, install pinned Python dependencies, or set required env
    vars.
  - *Fix*: Added complete fresh-clone setup instructions in `README.md` and
    verified on a clean clone (`C:\dev\RIPPLE_AUDIT_CLONE`).

- **A-08 — Benchmarks Omitted Memory Usage (`bench/run_benchmarks.py`)**
  - *Issue*: Benchmarks reported latency (median/p95) but not Ripple's memory
    footprint.
  - *Fix*: Added `tracemalloc` peak heap & process RSS measurement per workload
    at 10k, 100k, and 1M rows.

- **A-09 — Silent Fallback to In-Memory Store in Gateway (`gateway/src/index.js`)**
  - *Issue*: Unset `MONGODB_URI` silently fell back to an ephemeral in-memory
    store.
  - *Fix*: Require explicit `ALLOW_MEMORY_STORE=1` when `MONGODB_URI` is unset;
    otherwise exit with an error.

- **A-10 — Operator Graph Layout Overlap on 3+ Table Joins (`web/src/OperatorGraph.tsx`)**
  - *Issue*: Hardcoded `idx % 2` x-positions could collide on multi-join DAGs.
  - *Fix*: Compute topological depth per node and space siblings evenly per
    layer.

### LOW / VERIFIED CLEAN

- **UI numbers**: Verified `web/src/App.tsx` has zero hardcoded/fake metrics;
  `last_delta_ms` and `full_recompute_ms` come directly from server-side
  `time.perf_counter()` measurements.
- **Test integrity**: Verified all unit, property, fuzz, and crash tests assert
  real invariants and fail when broken. Noted transparently that
  `test_slow_subscriber_is_evicted_without_blocking_writer` replaces
  `sub.ws.send` to deterministically simulate TCP socket backpressure without
  OS loopback buffer flakiness.
