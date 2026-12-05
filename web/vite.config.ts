import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

// Dev: Vite serves the UI on 5173 and proxies API + WebSocket calls to the Python server.
const SERVER = "http://127.0.0.1:8765";

// The Jupyter widget packages end each file with the name of a source map that they do not ship. The
// tests load those packages file by file, and Vite warns about every missing map: 40 warnings that say
// nothing about Quire. So Vite gets these files without that last line.
const widgetPackagesWithoutMapNames: Plugin = {
  name: "quire:widget-packages-without-map-names",
  async load(id) {
    const file = id.split("?")[0]!;
    if (!file.includes("/@jupyter-widgets/") || !file.endsWith(".js")) return null;
    const code = await this.fs.readFile(file, { encoding: "utf8" });
    return code.replace(/\/\/# sourceMappingURL=\S+\s*$/, "");
  },
};

export default defineConfig({
  plugins: [react(), widgetPackagesWithoutMapNames],
  // The built app ships inside the Python package, so `pip install quireai` needs no Node.
  build: { outDir: "../server/src/quire/static", emptyOutDir: true },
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
