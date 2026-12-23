import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In Docker the API is another container; on a bare host it is on localhost.
const apiTarget = process.env.API_PROXY_TARGET ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: true,
    port: 5173,
    proxy: { "/api": { target: apiTarget, changeOrigin: true } },
    // File events do not cross a Windows bind mount into a Linux container, so the
    // dev container polls instead. Polling walks every watched file: keep it to source.
    watch: process.env.VITE_POLLING
      ? { usePolling: true, interval: 500, ignored: ["**/dist/**", "**/.pnpm-store/**"] }
      : undefined,
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});
