/**
 * Playwright configuration — the browser half of the test pyramid.
 * Location: frontend/playwright.config.ts
 *
 * Why this exists
 * ---------------
 * `test_platform_e2e.py` already drives the whole employer -> candidate ->
 * recruiter flow, but it drives it through FastAPI's TestClient. Everything
 * between the HTTP boundary and a person's screen -- routing, auth
 * rehydration, whether a button is wired to the call it claims to make -- is
 * untested by it, and that gap is where this codebase's defects have actually
 * lived:
 *
 *   * A `video_answer` question rendered a textarea, because AttemptRunner had
 *     no branch for the type. Every backend test passed.
 *   * Assigning a candidate emailed nobody, because the UI never called the
 *     route that sends. Every backend test passed.
 *   * `enableMediaPipe` was hardcoded true, so a disabled camera switch kept
 *     analysing. Every backend test passed.
 *
 * None of those are reachable from Python. All of them are reachable from a
 * browser pointed at the real app.
 *
 * Shape
 * -----
 * Two servers, started by Playwright and shared by the whole run: uvicorn on
 * 8000 and Vite on 5173, which is the pair the app already expects (the API
 * client defaults to localhost:8000 and CORS allows 5173). `reuseExistingServer`
 * means a developer with both already running pays nothing to re-run a test.
 *
 * Chromium only. The value here is "does the wiring work", not "does it work
 * in Safari" -- and three browsers is three times the CI minutes on a free
 * tier for a question these tests are not asking.
 */

import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { defineConfig, devices } from "@playwright/test";

const FRONTEND = "http://localhost:5173";

/**
 * Which Python runs the API.
 *
 * CI installs the backend's requirements into the job's interpreter, so bare
 * `python` is right there. A developer machine almost certainly has a venv in
 * backend/, and picking the system interpreter instead fails with "No module
 * named uvicorn" -- which reads like a broken test rather than the wrong
 * python. E2E_PYTHON overrides both.
 */
function backendPython(): string {
  if (process.env.E2E_PYTHON) return process.env.E2E_PYTHON;
  // This config is ESM, so __dirname does not exist.
  const here = path.dirname(fileURLToPath(import.meta.url));
  const venv = [
    path.resolve(here, "../backend/venv/Scripts/python.exe"),
    path.resolve(here, "../backend/venv/bin/python"),
  ].find(existsSync);
  return venv ?? "python";
}

export default defineConfig({
  testDir: "./e2e",
  // Vitest owns src/**; these own e2e/**. Neither should collect the other's.
  testMatch: /.*\.spec\.ts$/,

  // A browser test that fails once in twenty is worse than no test: it trains
  // people to re-run CI rather than read it. One retry in CI absorbs genuine
  // flake; none locally, so flake is visible while it is cheap to fix.
  retries: process.env.CI ? 1 : 0,
  // Serial. These share one backend and one JSON store, and parallel signups
  // against a shared rate limiter produce failures that look like app bugs.
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 10_000 },

  reporter: process.env.CI ? [["github"], ["list"]] : [["list"]],

  use: {
    baseURL: FRONTEND,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "off",
  },

  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],

  webServer: [
    {
      // STORAGE_BACKEND=json keeps this off any real Supabase project. The
      // store is a directory under backend/, and the tests use a unique
      // identity per run rather than trying to clean it -- the same thing the
      // Python suites do, for the same reason.
      command: `"${backendPython()}" -m uvicorn app:app --host 127.0.0.1 --port 8000`,
      cwd: "../backend",
      url: "http://127.0.0.1:8000/livez",
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      stdout: "pipe",
      stderr: "pipe",
      env: {
        STORAGE_BACKEND: "json",
        APP_ENV: "development",
        // The same fake provider the backend CI job uses: real code paths,
        // no model, no network, nothing to rate limit. Pointing these tests
        // at a real provider would make them slow, flaky and billable for a
        // question they are not asking.
        LLM_PROVIDER: "fake",
        STT_PROVIDER: "groq",
        JWT_SECRET_KEY: "e2e-only-not-a-real-secret",
        EXEC_PROVIDER: "disabled",
        OBJECT_STORE_BACKEND: "local",
      },
    },
    {
      command: "npm run dev",
      url: FRONTEND,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
});
