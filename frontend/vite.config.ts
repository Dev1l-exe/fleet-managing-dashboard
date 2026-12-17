import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8080",
        changeOrigin: true,
      },
      "/ws": {
        target: "ws://localhost:8080",
        ws: true,
      },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
    // noVNC 1.7 probes for WebCodecs H.264 support using top-level await.
    // Chrome 89+, Edge 89+, Firefox 89+ and Safari 15+ all support it.
    target: "es2022",
  },
});
