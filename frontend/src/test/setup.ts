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

// jsdom implements window.scrollTo but not Element.prototype.scrollTo, so any
// component that keeps a scrolling panel pinned to the bottom -- a chat log,
// a transcript -- throws on its first render here and takes every test in the
// file with it. Stubbed once rather than guarded in each component.
// The `in` check narrows Element.prototype to `never` for TypeScript, which
// knows scrollTo is declared, so the assignment is written through the
// prototype as a record. The runtime check is the point: jsdom's Element
// genuinely lacks it even though the DOM lib says otherwise.
const elementProto = Element.prototype as unknown as Record<string, unknown>;
if (typeof elementProto.scrollTo !== "function") {
  elementProto.scrollTo = vi.fn();
}

// Components are rendered in isolation here, so nothing should reach the
// network. Any fetch that does is a bug in the test, and failing loudly is
// better than a silent unhandled rejection or a hung suite.
global.fetch = vi.fn(() => {
  throw new Error(
    "A test made a real network call. Mock the API module instead of letting " +
      "the component reach out — tests that depend on a server are not unit tests.",
  );
}) as unknown as typeof fetch;

// jsdom implements neither of these; every browser implements both.
//
// URL.createObjectURL is how a streamed recording becomes something an
// <audio> element can play, and revokeObjectURL is how the blob behind it is
// released. Without stubs, anything that plays back audio throws on its first
// render here. Deliberately NOT no-ops that return the same string: the tests
// that matter assert a URL is revoked, and that needs a distinguishable one.
const urlCtor = URL as unknown as Record<string, unknown>;
if (typeof urlCtor.createObjectURL !== "function") {
  let objectUrlCount = 0;
  urlCtor.createObjectURL = vi.fn(() => `blob:jsdom/${++objectUrlCount}`);
  urlCtor.revokeObjectURL = vi.fn();
}

// Blob.text() is how a JSON body read as a blob gets parsed -- the playback
// endpoint answers with either JSON or audio, so its client asks for a blob
// and inspects the content type. jsdom's Blob stores the data but exposes no
// text(); FileReader is present, so this is a real read rather than a fake.
const blobProto = Blob.prototype as unknown as Record<string, unknown>;
if (typeof blobProto.text !== "function") {
  blobProto.text = function (this: Blob) {
    return new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(reader.error);
      reader.readAsText(this);
    });
  };
}
