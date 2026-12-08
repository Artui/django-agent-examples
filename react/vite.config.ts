import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

// The dev server proxies every backend prefix, so from the browser's point of
// view the app and the API share an origin. That is deliberate: it keeps CORS
// and cross-site cookie policy out of a demo whose subject is something else.
// Every app in the gallery does the same thing its own way.
//
// `GALLERY_BACKEND` moves the target: the comparison driver (`e2e/compare.mjs`) runs its
// own backend on another port.
export default defineConfig(({ mode }) => {
  const backend = loadEnv(mode, ".", "GALLERY_").GALLERY_BACKEND || "http://127.0.0.1:8000";
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        "/api": { target: backend, changeOrigin: true },
        "/agent/": { target: backend, changeOrigin: false },
        "/agents-home": { target: backend, changeOrigin: true },
        "/mcp-agent": { target: backend, changeOrigin: true },
        "/answers": { target: backend, changeOrigin: true },
      },
    },
  };
});
