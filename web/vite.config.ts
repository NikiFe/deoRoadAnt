import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The Rust backend (cargo run --release) serves the API and the pipeline exports on :8787.
// The Python service (perception re-scoring, AI) runs on :8788.
export default defineConfig({
  plugins: [react()],
  // MapLibre 6 loads its web worker as a sibling ES module; pre-bundling breaks that URL.
  optimizeDeps: { exclude: ["maplibre-gl"] },
  // MapLibre alone is about a megabyte; one chunk is fine for this app
  build: { chunkSizeWarningLimit: 1600 },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8787",
      "/data": "http://127.0.0.1:8787",
      "/svc": "http://127.0.0.1:8788",
    },
  },
});
