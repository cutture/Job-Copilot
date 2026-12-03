/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  // The extension's tests read its files; nothing else outside web/ is served.
  server: { fs: { allow: [".", "../extension"] } },
  test: { environment: "jsdom" },
});
