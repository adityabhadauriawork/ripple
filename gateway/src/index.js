import http from "node:http";
import jwt from "jsonwebtoken";
import mongoose from "mongoose";
import WebSocket, { WebSocketServer } from "ws";
import { createApp } from "./app.js";
import { createMemoryStore, createMongoStore } from "./models.js";
import { createRippleRpc } from "./rippleClient.js";

const PORT = Number(process.env.PORT || 4000);
const RIPPLE_WS_URL = process.env.RIPPLE_WS_URL || "ws://127.0.0.1:8765";
const RIPPLE_AUTH_TOKEN = process.env.RIPPLE_AUTH_TOKEN || "";
const MONGODB_URI = process.env.MONGODB_URI || "";
const ALLOW_MEMORY_STORE = process.env.ALLOW_MEMORY_STORE === "1";
const JWT_SECRET = process.env.JWT_SECRET || "";

async function start() {
  if (!JWT_SECRET || JWT_SECRET.length < 16) {
    throw new Error("JWT_SECRET environment variable must be set (>= 16 chars)");
  }

  let store;
  if (MONGODB_URI) {
    for (let attempt = 1; attempt <= 15; attempt++) {
      try {
        await mongoose.connect(MONGODB_URI, { serverSelectionTimeoutMS: 2000 });
        break;
      } catch (err) {
        if (attempt === 15) throw err;
        console.log(`Waiting for MongoDB (attempt ${attempt}/15)...`);
        await new Promise((r) => setTimeout(r, 1000));
      }
    }
    store = createMongoStore();
    console.log(`Connected to MongoDB at ${MONGODB_URI}`);
  } else if (ALLOW_MEMORY_STORE) {
    store = createMemoryStore();
    console.warn("WARNING: ALLOW_MEMORY_STORE=1 set; users/dashboards will NOT persist across restarts");
  } else {
    throw new Error(
      "MONGODB_URI is required (or set ALLOW_MEMORY_STORE=1 explicitly for ephemeral local dev)"
    );
  }

  const rippleRpc = createRippleRpc(RIPPLE_WS_URL, RIPPLE_AUTH_TOKEN);
  const app = createApp({ store, rippleRpc, jwtSecret: JWT_SECRET });
  const server = http.createServer(app);

  // Authenticated WebSocket proxy at /ws -> forwards live-view subscriptions to Ripple server
  const wss = new WebSocketServer({ server, path: "/ws" });
  wss.on("connection", (clientWs, req) => {
    const url = new URL(req.url || "/", "http://localhost");
    const token = url.searchParams.get("token") || "";
    try {
      jwt.verify(token, JWT_SECRET);
    } catch {
      clientWs.close(4401, "Unauthorized");
      return;
    }

    const headers = RIPPLE_AUTH_TOKEN
      ? { Authorization: `Bearer ${RIPPLE_AUTH_TOKEN}` }
      : undefined;
    const upstream = new WebSocket(RIPPLE_WS_URL, { headers });
    const pending = [];

    upstream.on("open", () => {
      for (const msg of pending) upstream.send(msg);
      pending.length = 0;
    });
    upstream.on("message", (data) => {
      if (clientWs.readyState === WebSocket.OPEN) {
        clientWs.send(data.toString());
      }
    });
    upstream.on("close", () => clientWs.close());
    upstream.on("error", () => clientWs.close());

    clientWs.on("message", (data) => {
      const text = data.toString();
      if (upstream.readyState === WebSocket.OPEN) {
        upstream.send(text);
      } else {
        pending.push(text);
      }
    });
    clientWs.on("close", () => upstream.close());
  });

  server.listen(PORT, () => {
    console.log(`Ripple gateway listening on http://0.0.0.0:${PORT} (upstream ${RIPPLE_WS_URL})`);
  });
}

start().catch((err) => {
  console.error("Failed to start gateway:", err.message || err);
  process.exit(1);
});
