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

---

## Follow-Up Audit Findings (Fixed & Verified)

- **A-11 (HIGH) — Fraud Demo Could Produce 0 Alerts (`gateway/src/app.js`, `server/demo_seed.py`)**
  - *Issue*: Random order sampling gave only a 5.5% per-order probability of
    hitting a high-risk account with `cents >= 50000`, producing `0` alerts on
    short runs.
  - *Fix*: Seeded baseline orders including 2 guaranteed high-risk high-value
    alerts on `demo/start`, and guaranteed at least 1 deterministic live fraud
    alert on every demo tick.
  - *Regression tests*: `tests/test_demo_seed.py` (fails if seeded alerts < 2
    or live WS `fraud_alerts` delta is missing) and `gateway/test/gateway.test.js`
    (fails if fewer than 3 seeded+live fraud orders are emitted).

- **A-12 (MEDIUM) — 50% Churn p95 Spike (`3,752 ms`) Profiled & Fixed (`ripple/operators/groupby.py`)**
  - *Root cause*: `cProfile` showed `GroupBy.step` consumed 74% of runtime
    (`6.24s / 8.45s`), dominated by `1,012,614` per-row generator frames
    (`tuple(row[c] for c in key_cols)`) and `1,012,624` `isinstance` calls (plus
    background CPU contention during the earlier run).
  - *Fix*: Added a single-key / single-sum fast path avoiding generator frames
    and replaced double `isinstance` checks with `type(val) is not int`.
  - *Result*: 50% churn median dropped from `538.1 ms` → `60.1 ms` (~9x faster)
    and p95 dropped from `3,752.5 ms` → `102.1 ms` (~36x lower).

- **A-13 (HIGH) — $O(|T|)$ Full-Table Dict Copy in `BaseTable.apply()` & `Accumulator.step()` Caught by 1M E2E Benchmark**
  - *Issue*: Measuring true E2E latency (`WS apply -> WAL fsync -> view step -> WS delta`)
    showed latency scaling linearly with table size (`4.2 ms` at 10k → `14.7 ms`
    at 100k → `168.5 ms` at 1M) because `BaseTable.apply()` called
    `self._state = self._state + delta`, copying the entire 1M-entry dict!
  - *Fix*: Mutate `BaseTable._data` and `Accumulator._data` in place in
    $O(|\Delta|)$ after atomic Phase-1 validation (while `.state` still returns
    an immutable snapshot).
  - *Result*: E2E latency (including disk `os.fsync()`) is now flat across table
    sizes: `3.035 ms` (10k) → `3.152 ms` (100k) → `3.350 ms` (1M) (**50x faster**
    at 1M rows).

- **A-14 & A-15 (MEDIUM) — Docker Compose `vite preview` Proxy & Cold MongoDB Startup Race**
  - *Issue*: `web/vite.config.ts` proxied `/api` and `/ws` to `localhost:4000`
    (breaking inside Docker) and `gateway/src/index.js` did not retry initial
    MongoDB connection while `mongo:7` finished booting.
  - *Fix*: Added configurable `VITE_PROXY_TARGET` / `VITE_WS_PROXY_TARGET` on
    `preview.proxy` in `web/vite.config.ts` + `docker-compose.yml`, and a
    15-attempt connect retry loop in `gateway/src/index.js` (`b466a00`).
  - *Verification*: Ran full `docker compose up --build -d` (`mongo:7`,
    `ripple-server`, `gateway`, `web`) and verified end-to-end: registration,
    login, saved dashboard surviving `docker compose restart gateway` in real
    MongoDB, unauthenticated `/ws` rejection (`4401`), SQL DDL + insert/update/delete,
    seeded + live `fraud_alerts` deltas, and `SIGKILL` + restart of
    `ripple-server` with WAL recovery and live WebSocket delta resumption.

### LOW / VERIFIED CLEAN

- **UI numbers**: Verified `web/src/App.tsx` has zero hardcoded/fake metrics;
  `last_delta_ms` and `full_recompute_ms` come directly from server-side
  `time.perf_counter()` measurements.
- **Test integrity**: Verified all unit, property, fuzz, and crash tests assert
  real invariants and fail when broken. Noted transparently that
  `test_slow_subscriber_is_evicted_without_blocking_writer` replaces
  `sub.ws.send` to deterministically simulate TCP socket backpressure without
  OS loopback buffer flakiness.
