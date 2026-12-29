import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const apiTarget = process.env.VITE_PROXY_TARGET || "http://localhost:4000";
const wsTarget = process.env.VITE_WS_PROXY_TARGET || "ws://localhost:4000";

const proxy = {
  "/api": apiTarget,
  "/ws": { target: wsTarget, ws: true },
};

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    port: 5173,
    proxy,
  },
  preview: {
    host: "0.0.0.0",
    port: 5173,
    proxy,
  },
});
