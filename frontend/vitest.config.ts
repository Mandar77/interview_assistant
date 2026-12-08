/**
 * Vitest configuration.
 * Location: frontend/vitest.config.ts
 *
 * The frontend had no tests at all -- not unit, not component, not end to end.
 * Every UI change was verified by a person looking at a browser, which does
 * not scale and does not run on a pull request.
 *
 * Separate from vite.config.ts on purpose: the app build should not carry test
 * configuration, and `tsc -p tsconfig.json` type-checks src/ without needing
 * jsdom or the matcher types in scope.
 */
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false, // Tailwind contributes nothing to assertions and costs seconds.
    include: ["src/**/*.{test,spec}.{ts,tsx}"],
    coverage: {
      provider: "v8",
      reporter: ["text-summary"],
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.{test,spec}.{ts,tsx}", "src/test/**", "src/main.tsx"],
    },
  },
});
