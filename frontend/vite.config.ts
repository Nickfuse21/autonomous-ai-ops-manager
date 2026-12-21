import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the UI calls /api on the Vite server, which forwards to the backend.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/api": process.env.VITE_PROXY_TARGET ?? "http://localhost:8000" },
  },
});
