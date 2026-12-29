import crypto from "node:crypto";
import bcrypt from "bcryptjs";
import cors from "cors";
import express from "express";
import jwt from "jsonwebtoken";

const REGIONS = ["north", "south", "east", "west"];
const MERCHANTS = ["acme_cloud", "hyper_pay", "nova_air", "lux_watch", "fast_wire"];

const DEMO_DDLS = [
  "CREATE TABLE accounts (id INTEGER, region TEXT, risk_tier TEXT)",
  "CREATE TABLE orders (id INTEGER, acct_id INTEGER, cents INTEGER, merchant TEXT)",
  "CREATE LIVE VIEW region_revenue AS SELECT a.region, COUNT(*) AS order_cnt, SUM(o.cents) AS total_cents FROM orders o INNER JOIN accounts a ON o.acct_id = a.id GROUP BY a.region",
  "CREATE LIVE VIEW fraud_alerts AS SELECT a.id AS acct_id, a.region, COUNT(*) AS flagged_cnt, SUM(o.cents) AS flagged_cents FROM orders o INNER JOIN accounts a ON o.acct_id = a.id WHERE o.cents >= 50000 AND a.risk_tier = 'high' GROUP BY a.id, a.region",
];

function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function createApp({ store, rippleRpc, jwtSecret }) {
  if (!jwtSecret || typeof jwtSecret !== "string" || jwtSecret.length < 16) {
    throw new Error("jwtSecret is required and must be at least 16 characters");
  }

  const app = express();
  app.use(cors());
  app.use(express.json());

  let demoActive = false;
  let demoTimeout = null;
  let demoOrderId = 1;
  let demoBatch = 0;
  const demoRng = mulberry32(42);

  async function runDemoTick() {
    if (!demoActive) return;
    demoBatch += 1;
    const entries = [];
    for (let i = 0; i < 4; i++) {
      // Guarantee at least one live fraud-alert order per tick on a high-risk account (id % 4 === 0).
      const forceFraud = i === 0;
      const acctId = forceFraud
        ? 4 * (1 + (demoBatch % 5))
        : 1 + Math.floor(demoRng() * 20);
      const highVal = forceFraud || demoRng() < 0.25;
      const cents = highVal
        ? 55000 + Math.floor(demoRng() * 95000)
        : 500 + Math.floor(demoRng() * 15000);
      const merchant = MERCHANTS[Math.floor(demoRng() * MERCHANTS.length)];
      entries.push([[demoOrderId++, acctId, cents, merchant], 1]);
    }
    try {
      await rippleRpc({
        type: "apply",
        tx_id: `demo-batch-${demoBatch}-${Date.now()}`,
        changes: { orders: entries },
      });
    } catch {
      // Keep loop alive across transient engine restarts
    }
    if (demoActive) {
      demoTimeout = setTimeout(runDemoTick, 700);
    }
  }

  function requireAuth(req, res, next) {
    const header = req.headers.authorization || "";
    const token = header.startsWith("Bearer ") ? header.slice(7) : null;
    if (!token) return res.status(401).json({ error: "Authentication required" });
    try {
      req.user = jwt.verify(token, jwtSecret);
      next();
    } catch {
      return res.status(401).json({ error: "Invalid or expired token" });
    }
  }

  app.get("/api/health", (_req, res) => {
    res.json({ ok: true, demoRunning: demoActive });
  });

  app.post("/api/auth/register", async (req, res) => {
    const { email, password } = req.body || {};
    if (!email || !password || String(password).length < 6) {
      return res.status(400).json({ error: "Valid email and password (>= 6 chars) required" });
    }
    const existing = await store.findUserByEmail(email);
    if (existing) return res.status(409).json({ error: "Email already registered" });

    const passwordHash = await bcrypt.hash(String(password), 10);
    const user = await store.createUser(email, passwordHash);
    const token = jwt.sign({ userId: user.id, email: user.email }, jwtSecret, {
      expiresIn: "7d",
    });
    res.status(201).json({ token, user: { id: user.id, email: user.email } });
  });

  app.post("/api/auth/login", async (req, res) => {
    const { email, password } = req.body || {};
    if (!email || !password) {
      return res.status(400).json({ error: "Email and password required" });
    }
    const user = await store.findUserByEmail(email);
    if (!user) return res.status(401).json({ error: "Invalid credentials" });

    const ok = await bcrypt.compare(String(password), user.passwordHash);
    if (!ok) return res.status(401).json({ error: "Invalid credentials" });

    const token = jwt.sign({ userId: user.id, email: user.email }, jwtSecret, {
      expiresIn: "7d",
    });
    res.json({ token, user: { id: user.id, email: user.email } });
  });

  app.get("/api/dashboards", requireAuth, async (req, res) => {
    const items = await store.listDashboards(req.user.userId);
    res.json({ dashboards: items });
  });

  app.post("/api/dashboards", requireAuth, async (req, res) => {
    const { name, views = [], sqlSnippets = [] } = req.body || {};
    if (!name || !String(name).trim()) {
      return res.status(400).json({ error: "Dashboard name is required" });
    }
    const created = await store.createDashboard(req.user.userId, {
      name: String(name).trim(),
      views,
      sqlSnippets,
    });
    res.status(201).json({ dashboard: created });
  });

  app.delete("/api/dashboards/:id", requireAuth, async (req, res) => {
    const deleted = await store.deleteDashboard(req.user.userId, req.params.id);
    if (!deleted) return res.status(404).json({ error: "Dashboard not found" });
    res.json({ deleted: true });
  });

  app.get("/api/status", async (_req, res) => {
    try {
      const reply = await rippleRpc({ type: "status" });
      res.json({ ...reply, demoRunning: demoActive });
    } catch (err) {
      res.status(502).json({ error: String(err.message || err) });
    }
  });

  app.post("/api/sql", requireAuth, async (req, res) => {
    const { sql, tx_id } = req.body || {};
    if (!sql || typeof sql !== "string") {
      return res.status(400).json({ error: "sql string is required" });
    }
    try {
      const reply = await rippleRpc({
        type: "ddl",
        tx_id: tx_id || `ddl-${crypto.randomUUID()}`,
        sql,
      });
      if (reply.type === "error") return res.status(400).json(reply);
      res.json(reply);
    } catch (err) {
      res.status(502).json({ error: String(err.message || err) });
    }
  });

  app.post("/api/apply", requireAuth, async (req, res) => {
    const { changes, tx_id } = req.body || {};
    if (!changes || typeof changes !== "object") {
      return res.status(400).json({ error: "changes object is required" });
    }
    try {
      const reply = await rippleRpc({
        type: "apply",
        tx_id: tx_id || `tx-${crypto.randomUUID()}`,
        changes,
      });
      if (reply.type === "error") return res.status(400).json(reply);
      res.json(reply);
    } catch (err) {
      res.status(502).json({ error: String(err.message || err) });
    }
  });

  app.post("/api/demo/start", requireAuth, async (_req, res) => {
    try {
      for (let i = 0; i < DEMO_DDLS.length; i++) {
        await rippleRpc({
          type: "ddl",
          tx_id: `demo-ddl-${i + 1}`,
          sql: DEMO_DDLS[i],
        });
      }
      const accounts = [];
      for (let aid = 1; aid <= 20; aid++) {
        accounts.push([[aid, REGIONS[aid % REGIONS.length], aid % 4 === 0 ? "high" : "normal"], 1]);
      }
      await rippleRpc({
        type: "apply",
        tx_id: "demo-seed-accounts",
        changes: { accounts },
      });

      // Seed initial baseline orders including guaranteed high-risk fraud alerts.
      await rippleRpc({
        type: "apply",
        tx_id: "demo-seed-orders",
        changes: {
          orders: [
            [[900001, 4, 75000, "lux_watch"], 1],
            [[900002, 8, 92000, "fast_wire"], 1],
            [[900003, 1, 2400, "acme_cloud"], 1],
          ],
        },
      });

      if (!demoActive) {
        demoActive = true;
        demoTimeout = setTimeout(runDemoTick, 200);
      }
      res.json({ demoRunning: true });
    } catch (err) {
      res.status(502).json({ error: String(err.message || err) });
    }
  });

  app.post("/api/demo/stop", requireAuth, (_req, res) => {
    demoActive = false;
    if (demoTimeout) {
      clearTimeout(demoTimeout);
      demoTimeout = null;
    }
    res.json({ demoRunning: false });
  });

  return app;
}
