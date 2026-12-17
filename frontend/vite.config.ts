/// <reference types="vitest" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 3800,
    proxy: { "/api": { target: "http://localhost:3801", changeOrigin: true } },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test-setup.ts"],
    // theme.test.ts 要讀樣式表的原文檢查對比與色碼
    css: { include: [/styles\.css/] },
  },
});
