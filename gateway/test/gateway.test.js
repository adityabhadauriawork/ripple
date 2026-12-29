import assert from "node:assert/strict";
import http from "node:http";
import test from "node:test";
import { createApp } from "../src/app.js";
import { createMemoryStore } from "../src/models.js";

const TEST_SECRET = "test-jwt-secret-at-least-16-chars";

function startTestServer(app) {
  return new Promise((resolve) => {
    const srv = http.createServer(app);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      resolve({ server: srv, baseUrl: `http://127.0.0.1:${port}` });
    });
  });
}

test("createApp rejects missing or weak jwtSecret (regression A-03)", () => {
  const store = createMemoryStore();
  const mockRpc = async () => ({ type: "ack", seq: 1 });
  assert.throws(() => createApp({ store, rippleRpc: mockRpc, jwtSecret: "" }));
  assert.throws(() => createApp({ store, rippleRpc: mockRpc, jwtSecret: "short" }));
});

test("auth register/login hashes password and protects dashboards & mutation routes (A-02)", async () => {
  const store = createMemoryStore();
  const mockRpc = async (payload) => ({ type: "ack", seq: 1, echo: payload.type });
  const app = createApp({ store, rippleRpc: mockRpc, jwtSecret: TEST_SECRET });
  const { server, baseUrl } = await startTestServer(app);

  try {
    // Unauthenticated access to dashboards AND mutation endpoints must return 401
    assert.equal((await fetch(`${baseUrl}/api/dashboards`)).status, 401);
    assert.equal(
      (
        await fetch(`${baseUrl}/api/sql`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ sql: "CREATE TABLE t (id INTEGER)" }),
        })
      ).status,
      401
    );
    assert.equal(
      (
        await fetch(`${baseUrl}/api/apply`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ changes: {} }),
        })
      ).status,
      401
    );
    assert.equal(
      (await fetch(`${baseUrl}/api/demo/start`, { method: "POST" })).status,
      401
    );

    // Register user
    const reg = await fetch(`${baseUrl}/api/auth/register`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: "alice@example.com", password: "password123" }),
    });
    assert.equal(reg.status, 201);
    const regBody = await reg.json();
    assert.ok(regBody.token);

    // Stored password must be bcrypt-hashed, never plaintext
    const storedUser = await store.findUserByEmail("alice@example.com");
    assert.notEqual(storedUser.passwordHash, "password123");
    assert.ok(storedUser.passwordHash.startsWith("$2"));

    // Wrong password rejected
    const badLogin = await fetch(`${baseUrl}/api/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: "alice@example.com", password: "wrong" }),
    });
    assert.equal(badLogin.status, 401);

    // Valid login succeeds
    const goodLogin = await fetch(`${baseUrl}/api/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: "alice@example.com", password: "password123" }),
    });
    assert.equal(goodLogin.status, 200);
    const { token } = await goodLogin.json();

    // Authenticated SQL call succeeds
    const sqlRes = await fetch(`${baseUrl}/api/sql`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ sql: "CREATE TABLE t (id INTEGER)" }),
    });
    assert.equal(sqlRes.status, 200);

    // Create, list, and delete saved dashboard
    const createRes = await fetch(`${baseUrl}/api/dashboards`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({ name: "Fraud Monitor", views: ["fraud_alerts"] }),
    });
    assert.equal(createRes.status, 201);
    const { dashboard } = await createRes.json();
    assert.equal(dashboard.name, "Fraud Monitor");

    const listRes = await fetch(`${baseUrl}/api/dashboards`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    const listBody = await listRes.json();
    assert.equal(listBody.dashboards.length, 1);

    const delRes = await fetch(`${baseUrl}/api/dashboards/${dashboard.id}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${token}` },
    });
    assert.equal(delRes.status, 200);
  } finally {
    server.close();
  }
});

test("fraud demo reliably seeds and emits live high-risk high-value orders", async () => {
  const store = createMemoryStore();
  const appliedOrders = [];
  const mockRpc = async (payload) => {
    if (payload.type === "apply" && payload.changes?.orders) {
      appliedOrders.push(...payload.changes.orders);
    }
    return { type: "ack", seq: 1 };
  };
  const app = createApp({ store, rippleRpc: mockRpc, jwtSecret: TEST_SECRET });
  const { server, baseUrl } = await startTestServer(app);

  try {
    const reg = await fetch(`${baseUrl}/api/auth/register`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: "demo@example.com", password: "password123" }),
    });
    const { token } = await reg.json();

    const startRes = await fetch(`${baseUrl}/api/demo/start`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    });
    assert.equal(startRes.status, 200);

    // Wait for at least one live tick (initial tick fires at 200ms)
    await new Promise((r) => setTimeout(r, 450));
    await fetch(`${baseUrl}/api/demo/stop`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    });

    const isFraudOrder = ([[_id, acctId, cents]]) => acctId % 4 === 0 && cents >= 50000;
    const fraudOrders = appliedOrders.filter(isFraudOrder);
    // Must have >= 2 seeded fraud orders + >= 1 live-tick fraud order
    assert.ok(
      fraudOrders.length >= 3,
      `Expected >= 3 fraud-triggering orders (seeded + live), got ${fraudOrders.length}`
    );
  } finally {
    server.close();
  }
});
