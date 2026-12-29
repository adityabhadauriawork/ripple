import assert from "node:assert/strict";
import http from "node:http";
import test from "node:test";
import { createApp } from "../src/app.js";
import { createMemoryStore } from "../src/models.js";

function startTestServer(app) {
  return new Promise((resolve) => {
    const srv = http.createServer(app);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      resolve({ server: srv, baseUrl: `http://127.0.0.1:${port}` });
    });
  });
}

test("auth register/login hashes password and protects dashboards CRUD", async () => {
  const store = createMemoryStore();
  const mockRpc = async (payload) => ({ type: "ack", seq: 1, echo: payload.type });
  const app = createApp({ store, rippleRpc: mockRpc, jwtSecret: "test-secret" });
  const { server, baseUrl } = await startTestServer(app);

  try {
    // Unauthenticated access to dashboards is rejected
    const unauth = await fetch(`${baseUrl}/api/dashboards`);
    assert.equal(unauth.status, 401);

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
