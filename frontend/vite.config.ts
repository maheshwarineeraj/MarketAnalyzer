import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Build straight into the Python package so `analyzer serve` can host the app
// with no copy step and no second server in production.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../analyzer/web/static",
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    // During `npm run dev` the API still comes from the Python server.
    proxy: { "/api": "http://127.0.0.1:8811" },
  },
});
