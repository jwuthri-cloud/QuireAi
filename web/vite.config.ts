import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Dev: Vite serves the UI on 5173 and proxies API + WebSocket calls to the Python server.
const SERVER = "http://127.0.0.1:8765";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": SERVER,
      "/ws": { target: SERVER, ws: true },
    },
  },
});
