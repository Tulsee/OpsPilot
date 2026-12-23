import { copyFileSync } from "node:fs";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The API page at /docs uses these files unchanged, so it needs no other website.
const SWAGGER = ["swagger-ui.css", "swagger-ui-bundle.js", "swagger-ui-bundle.js.LICENSE.txt", "favicon-32x32.png", "LICENSE", "NOTICE"];
const apiDocs = {
  name: "api-docs",
  apply: "build" as const,
  closeBundle() {
    for (const f of SWAGGER) copyFileSync(`node_modules/swagger-ui-dist/${f}`, `dist/assets/api-docs/${f}`);
  },
};

export default defineConfig({
  plugins: [react(), apiDocs],
  server: { proxy: { "/api": "http://127.0.0.1:8000", "/health": "http://127.0.0.1:8000" } },
  build: { assetsInlineLimit: 0 },
  test: { environment: "jsdom", include: ["tests/**/*.test.tsx"] },
});
