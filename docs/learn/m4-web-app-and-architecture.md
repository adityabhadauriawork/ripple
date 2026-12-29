# Milestone 4 — Full-Stack Web App, Gateway, Demo & CI

## How It Works
- **Node + Express Gateway (`gateway/`)**: Handles user registration/login with
  `bcryptjs` password hashing and JWTs, persists users and saved dashboards in
  MongoDB (Mongoose)—keeping relational data strictly in Ripple—and proxies
  both REST DDL/apply calls and `/ws` live-view subscriptions to the Python
  Ripple server.
- **React + TypeScript UI (`web/`)**: Connects over `/ws`, receives an initial
  `snapshot`, and folds numbered `delta` Z-set entries directly into React
  state. Renders live tables, bar charts, an SVG operator graph from
  `view.graph`, a SQL editor, and a latency comparison panel showing server-
  measured `last_delta_ms` vs `full_recompute_ms`.
- **Seeded Fraud Demo (`server/demo_seed.py` & `/api/demo/start`)**: Creates
  `accounts` and `orders` tables plus `region_revenue` and `fraud_alerts` live
  views, then streams deterministic seeded order batches.
- **Ops**: `docker-compose.yml` wires `mongo`, `ripple-server`, `gateway`, and
  `web`; `.github/workflows/ci.yml` runs Python `pytest`, Gateway `npm test`,
  and Web `npm run build`.

## Likely Interview Questions & Answers

**Q1: Why put MongoDB only behind the gateway for users/dashboards instead of storing query data there?**
> Separating control-plane metadata (users, saved dashboards) from the
> data-plane incremental engine keeps Ripple's core engine pure, self-contained,
> and focused on DBSP incremental view maintenance.

**Q2: How does the browser UI update its table without re-fetching all rows on every change?**
> The browser keeps a `Map<rowKey, {row, weight}>` populated from the initial
> `snapshot`. On each WebSocket `delta` frame, it adds `deltaWeight` to each
> affected row and removes entries whose weight hits `0`—the exact same Z-set
> algebra running in the browser!
