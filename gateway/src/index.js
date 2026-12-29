import http from "node:http";
import mongoose from "mongoose";
import WebSocket, { WebSocketServer } from "ws";
import { createApp } from "./app.js";
import { createMemoryStore, createMongoStore } from "./models.js";
import { createRippleRpc } from "./rippleClient.js";

const PORT = Number(process.env.PORT || 4000);
const RIPPLE_WS_URL = process.env.RIPPLE_WS_URL || "ws://127.0.0.1:8765";
const MONGODB_URI = process.env.MONGODB_URI || "";
const JWT_SECRET = process.env.JWT_SECRET || "dev-ripple-secret";

async function start() {
  let store;
  if (MONGODB_URI) {
    await mongoose.connect(MONGODB_URI);
    store = createMongoStore();
    console.log(`Connected to MongoDB at ${MONGODB_URI}`);
  } else {
    store = createMemoryStore();
    console.log("MONGODB_URI not set; using in-memory user/dashboard store");
  }

  const rippleRpc = createRippleRpc(RIPPLE_WS_URL);
  const app = createApp({ store, rippleRpc, jwtSecret: JWT_SECRET });
  const server = http.createServer(app);

  // WebSocket proxy at /ws -> forwards browser live-view subscriptions to Ripple server
  const wss = new WebSocketServer({ server, path: "/ws" });
  wss.on("connection", (clientWs) => {
    const upstream = new WebSocket(RIPPLE_WS_URL);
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
  console.error("Failed to start gateway:", err);
  process.exit(1);
});
