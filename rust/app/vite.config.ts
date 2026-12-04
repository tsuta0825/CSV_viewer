import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 画面のソースは ui/、出力は dist/（Tauri が exe に入れる）。
export default defineConfig({
  root: "ui",
  plugins: [react()],
  clearScreen: false,
  server: { port: 5173, strictPort: true },
  build: { outDir: "../dist", emptyOutDir: true, target: "es2022" },
});
