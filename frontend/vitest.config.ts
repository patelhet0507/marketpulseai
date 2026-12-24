import path from "node:path";
import { defineConfig } from "vitest/config";

// The React plugin is intentionally omitted here: Vitest uses esbuild to
// transform TSX (tsconfig jsx=react-jsx), and mixing the project's Vite 6
// plugin types with Vitest's bundled Vite version causes type conflicts.
export default defineConfig({
  resolve: {
    alias: { "@": path.resolve(__dirname, "./src") },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
  },
});
