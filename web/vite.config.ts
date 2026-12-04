import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Dev: Vite serves the UI on 5173 and proxies API + WebSocket calls to the Python server.
const SERVER = "http://127.0.0.1:8765";

export default defineConfig({
  plugins: [react()],
  // The theme test reads the style sheets as text; by default vitest hands tests an empty string for CSS.
  test: { css: true },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": SERVER,
      "/ws": { target: SERVER, ws: true },
      "/terminal": { target: SERVER, ws: true },
    },
  },
});
