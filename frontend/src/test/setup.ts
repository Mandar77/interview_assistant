/**
 * Test environment setup.
 * Location: frontend/src/test/setup.ts
 */
import "@testing-library/jest-dom/vitest";
import { afterEach, vi } from "vitest";
import { cleanup } from "@testing-library/react";

afterEach(cleanup);

// jsdom implements neither of these, and both are used at module scope by
// components under test -- ThemeProvider reads matchMedia during its first
// render, so without this every test that mounts the app tree throws before
// reaching its assertion.
Object.defineProperty(window, "matchMedia", {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }),
});

window.scrollTo = vi.fn();

// Components are rendered in isolation here, so nothing should reach the
// network. Any fetch that does is a bug in the test, and failing loudly is
// better than a silent unhandled rejection or a hung suite.
global.fetch = vi.fn(() => {
  throw new Error(
    "A test made a real network call. Mock the API module instead of letting " +
      "the component reach out — tests that depend on a server are not unit tests.",
  );
}) as unknown as typeof fetch;
