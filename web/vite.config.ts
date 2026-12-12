/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": { target: process.env.API_URL ?? "http://localhost:8000", changeOrigin: false } } },
  preview: { proxy: { "/api": { target: process.env.API_URL ?? "http://localhost:8000", changeOrigin: false } } },
  test: { environment: "jsdom", include: ["src/**/*.test.{ts,tsx}"] },
});
