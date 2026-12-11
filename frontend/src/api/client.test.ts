/**
 * API client retry and failure-description tests.
 * Location: frontend/src/api/client.test.ts
 *
 * The hosted backend runs on one small instance. Measured against production
 * before this existed: three failures in seven calls to /questions/generate
 * over ten minutes, every one of which would have succeeded on a second
 * attempt. Each one threw a candidate out of their interview.
 *
 * Two things are worth holding here, and the second is the dangerous one:
 *
 *   * a transient capacity failure is retried once, honouring Retry-After;
 *   * a POST that *creates* something is never retried. Repeating
 *     /recruiter/decision emails a candidate twice; repeating /auth/signup
 *     makes a second account. An over-eager retry is a far worse bug than the
 *     one it fixes, because it is silent and it reaches real people.
 */
import MockAdapter from "axios-mock-adapter";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, describeRequestFailure } from "./client";

let mock: MockAdapter;

beforeEach(() => {
  mock = new MockAdapter(api);
  vi.spyOn(console, "log").mockImplementation(() => {});
  vi.spyOn(console, "warn").mockImplementation(() => {});
  vi.spyOn(console, "error").mockImplementation(() => {});
  // The interceptor sleeps between attempts. Collapse it so the suite does
  // not spend seconds waiting for a backoff whose duration is asserted
  // separately, by reading Retry-After.
  vi.spyOn(globalThis, "setTimeout").mockImplementation(((fn: () => void) => {
    fn();
    return 0 as unknown as ReturnType<typeof setTimeout>;
  }) as typeof setTimeout);
});

afterEach(() => {
  mock.restore();
  vi.restoreAllMocks();
});

describe("retrying transient capacity failures", () => {
  it("retries a saturated generate and returns the second answer", async () => {
    mock
      .onPost("/questions/generate")
      .replyOnce(503, { detail: "busy" }, { "retry-after": "1" })
      .onPost("/questions/generate")
      .replyOnce(200, { questions: [{ id: "q1" }] });

    const res = await api.post("/questions/generate", {});
    expect(res.status).toBe(200);
    expect(res.data.questions).toHaveLength(1);
    expect(mock.history.post).toHaveLength(2);
  });

  it("retries a platform 502", async () => {
    mock.onPost("/questions/generate").replyOnce(502).onPost("/questions/generate").replyOnce(200, { questions: [] });

    await expect(api.post("/questions/generate", {})).resolves.toMatchObject({ status: 200 });
    expect(mock.history.post).toHaveLength(2);
  });

  it("retries when no response arrived at all", async () => {
    // A platform error page without CORS headers reaches the browser as a
    // network error, not as the 502 it actually was.
    mock
      .onPost("/questions/generate")
      .networkErrorOnce()
      .onPost("/questions/generate")
      .replyOnce(200, { questions: [] });

    await expect(api.post("/questions/generate", {})).resolves.toMatchObject({ status: 200 });
    expect(mock.history.post).toHaveLength(2);
  });

  it("gives up after one retry instead of hammering a struggling box", async () => {
    mock.onPost("/questions/generate").reply(503, { detail: "busy" });

    await expect(api.post("/questions/generate", {})).rejects.toBeTruthy();
    expect(mock.history.post).toHaveLength(2); // original + one retry, no more
  });

  it("retries GET generally", async () => {
    mock.onGet("/config").replyOnce(503).onGet("/config").replyOnce(200, { ok: true });

    await expect(api.get("/config")).resolves.toMatchObject({ status: 200 });
    expect(mock.history.get).toHaveLength(2);
  });
});

describe("what must never be retried", () => {
  it("does not repeat a recruiter decision", async () => {
    // Advance and Reject email the candidate. Twice is not a slower success,
    // it is a second email to a real person.
    mock.onPost("/recruiter/decision").reply(503, { detail: "busy" });

    await expect(api.post("/recruiter/decision", { verdict: "reject" })).rejects.toBeTruthy();
    expect(mock.history.post).toHaveLength(1);
  });

  it("does not repeat a signup", async () => {
    mock.onPost("/auth/signup").reply(502);

    await expect(api.post("/auth/signup", {})).rejects.toBeTruthy();
    expect(mock.history.post).toHaveLength(1);
  });

  it("does not repeat an attempt submission", async () => {
    mock.onPost("/workspace/attempts/submit").reply(503);

    await expect(api.post("/workspace/attempts/submit", {})).rejects.toBeTruthy();
    expect(mock.history.post).toHaveLength(1);
  });

  it("does not retry a 4xx, which a second identical request cannot fix", async () => {
    mock.onPost("/questions/generate").reply(422, { detail: "job_description is required" });

    await expect(api.post("/questions/generate", {})).rejects.toBeTruthy();
    expect(mock.history.post).toHaveLength(1);
  });

  it("does not retry a timeout, which would double an already long wait", async () => {
    mock.onPost("/questions/generate").timeout();

    await expect(api.post("/questions/generate", {})).rejects.toBeTruthy();
    expect(mock.history.post).toHaveLength(1);
  });
});

describe("describing a failure to a person", () => {
  const kept = "Your job description has been kept.";

  it("separates busy from broken", () => {
    const busy = describeRequestFailure({
      isAxiosError: true,
      response: { status: 503, data: { detail: "The server is busy generating for other people." } },
    });
    expect(busy).toContain("busy generating for other people");
    expect(busy).not.toMatch(/couldn't reach/i);
  });

  it("falls back to its own wording when the server sent no detail", () => {
    const busy = describeRequestFailure({ isAxiosError: true, response: { status: 503 } });
    expect(busy).toMatch(/busy/i);
    expect(busy).toMatch(/try again/i);
  });

  it("explains a 502 as brief rather than fatal", () => {
    expect(describeRequestFailure({ isAxiosError: true, response: { status: 502 } })).toMatch(
      /too busy to answer/i,
    );
  });

  it("names an unexpected status rather than guessing", () => {
    expect(describeRequestFailure({ isAxiosError: true, response: { status: 500 } })).toContain(
      "(500)",
    );
  });

  it("recognises a timeout", () => {
    expect(describeRequestFailure({ isAxiosError: true, code: "ECONNABORTED" })).toMatch(
      /took too long/i,
    );
  });

  it("says unreachable only when there was genuinely no response", () => {
    expect(describeRequestFailure({ isAxiosError: true, message: "Network Error" })).toMatch(
      /couldn't reach/i,
    );
  });

  it("appends the reassurance when one is given, and not otherwise", () => {
    expect(describeRequestFailure({ isAxiosError: true, response: { status: 500 } }, kept)).toContain(kept);
    expect(describeRequestFailure({ isAxiosError: true, response: { status: 500 } })).not.toContain(kept);
  });
});

describe("the axios instance itself", () => {
  it("talks to /v1 under the configured base", () => {
    expect(api.defaults.baseURL).toMatch(/\/v1$/);
  });

  it("keeps a timeout, so a hung provider cannot pin the tab open forever", () => {
    expect(api.defaults.timeout).toBeGreaterThan(0);
  });
});
