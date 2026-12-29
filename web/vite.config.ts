import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Em desenvolvimento, /api vai para o backend FastAPI (python -m verificador.api).
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": "http://127.0.0.1:8000", "/guia": "http://127.0.0.1:8000", "/golden-lab": "http://127.0.0.1:8000" },
  },
});
