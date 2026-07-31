import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// La build est émise directement dans app/static : FastAPI sert la SPA.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../app/static",
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://localhost:8000",
    },
  },
});
