/**
 * recordings — one call site, two server shapes.
 * Location: frontend/src/api/recordings.test.ts
 *
 * The playback endpoint answers with JSON when the store can sign a URL and
 * with raw audio when it cannot, and both are a 200. A caller that assumed
 * one shape would work perfectly on whichever tier it was written against and
 * break silently on the other.
 *
 * The object-URL release is the other half. A streamed recording pins its
 * whole blob in memory until revoked, and a reviewer drawer opened and closed
 * all afternoon would otherwise accumulate them.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("./client", () => ({ api: { get, post } }));

import { fetchPlayback, uploadAnswerFile, uploadRecording } from "./recordings";

beforeEach(() => {
  get.mockReset();
  post.mockReset();
});

describe("fetchPlayback", () => {
  it("uses the signed URL when the server sends one", async () => {
    const json = JSON.stringify({ mode: "url", url: "https://cdn.example/sig?token=abc" });
    get.mockResolvedValue({
      data: new Blob([json], { type: "application/json" }),
      headers: { "content-type": "application/json" },
    });

    const playback = await fetchPlayback("att-1", "q1");

    expect(playback.url).toBe("https://cdn.example/sig?token=abc");
  });

  it("does not create an object URL for a signed URL", async () => {
    const createSpy = vi.spyOn(URL, "createObjectURL");
    get.mockResolvedValue({
      data: new Blob([JSON.stringify({ url: "https://cdn.example/sig" })], {
        type: "application/json",
      }),
      headers: { "content-type": "application/json" },
    });

    const playback = await fetchPlayback("att-1", "q1");
    playback.release();

    expect(createSpy).not.toHaveBeenCalled();
    createSpy.mockRestore();
  });

  it("wraps streamed audio in an object URL", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:fake-1");
    get.mockResolvedValue({
      data: new Blob([new Uint8Array([1, 2, 3])], { type: "audio/webm" }),
      headers: { "content-type": "audio/webm" },
    });

    const playback = await fetchPlayback("att-1", "q1");

    expect(playback.url).toBe("blob:fake-1");
  });

  it("revokes that object URL when released", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:fake-2");
    const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    get.mockResolvedValue({
      data: new Blob([new Uint8Array([1])], { type: "audio/webm" }),
      headers: { "content-type": "audio/webm" },
    });

    const playback = await fetchPlayback("att-1", "q1");
    playback.release();

    expect(revoke).toHaveBeenCalledWith("blob:fake-2");
  });

  it("percent-encodes the ids it puts in the path", async () => {
    get.mockResolvedValue({
      data: new Blob([new Uint8Array([1])], { type: "audio/webm" }),
      headers: { "content-type": "audio/webm" },
    });
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:x");

    await fetchPlayback("att 1", "q/1");

    expect(get.mock.calls[0][0]).toBe("/api/v1/recordings/att%201/q%2F1");
  });
});

describe("uploadRecording", () => {
  it("sends the audio as multipart form data", async () => {
    post.mockResolvedValue({ data: { file_ref: "attempts/att-1/answers/q1.webm" } });
    const blob = new Blob([new Uint8Array([1, 2, 3])], { type: "audio/webm" });

    const stored = await uploadRecording("att-1", "q1", blob);

    expect(stored.file_ref).toBe("attempts/att-1/answers/q1.webm");
    const [url, body] = post.mock.calls[0];
    expect(url).toBe("/api/v1/recordings/att-1/q1");
    expect(body).toBeInstanceOf(FormData);
    expect((body as FormData).get("audio")).toBeInstanceOf(Blob);
  });
});

/**
 * Progress reporting.
 *
 * These matter more than they look. The caller turns the number into a rail
 * on a button and into the words "Uploading… 42%", and a candidate deciding
 * whether a stalled upload needs restarting is acting on it. Reporting a
 * fabricated number would be worse than reporting nothing, so the one case
 * that has to be right is the one where the browser cannot say how big the
 * body is: that reports null, and the UI falls back to a spinner.
 */
describe("upload progress", () => {
  /** Run whatever onUploadProgress the call was configured with. */
  function fire(event: { loaded: number; total?: number; progress?: number }) {
    const config = post.mock.calls[0][2];
    config.onUploadProgress(event);
  }

  it("prefers the fraction axios computed over the raw byte counts", async () => {
    // The two agree in every real event, so passing consistent values here
    // would assert nothing: deleting the whole `progress` branch would still
    // pass, because the fallback arrives at the same number. Disagreeing
    // values are the only way to say which input is authoritative.
    post.mockResolvedValue({ data: { file_ref: "k" } });
    const seen: (number | null)[] = [];

    await uploadAnswerFile("att-1", "q1", new File(["x"], "a.pdf"), (p) => seen.push(p));
    fire({ loaded: 1, total: 1000, progress: 0.5 });

    expect(seen).toEqual([50]);
  });

  it("falls back to loaded over total when axios omits the fraction", async () => {
    post.mockResolvedValue({ data: { file_ref: "k" } });
    const seen: (number | null)[] = [];

    await uploadAnswerFile("att-1", "q1", new File(["x"], "a.pdf"), (p) => seen.push(p));
    fire({ loaded: 250, total: 1000 });

    expect(seen).toEqual([25]);
  });

  it("reports null rather than a guess when the total is unknown", async () => {
    post.mockResolvedValue({ data: { file_ref: "k" } });
    const seen: (number | null)[] = [];

    await uploadAnswerFile("att-1", "q1", new File(["x"], "a.pdf"), (p) => seen.push(p));
    fire({ loaded: 9000 });
    fire({ loaded: 9000, total: 0 });

    expect(seen).toEqual([null, null]);
  });

  it("clamps, so a server that over-reports cannot push the rail past full", async () => {
    post.mockResolvedValue({ data: { file_ref: "k" } });
    const seen: (number | null)[] = [];

    await uploadAnswerFile("att-1", "q1", new File(["x"], "a.pdf"), (p) => seen.push(p));
    fire({ loaded: 2000, total: 1000, progress: 2 });
    fire({ loaded: -5, total: 1000, progress: -0.2 });

    expect(seen).toEqual([100, 0]);
  });

  it("configures no progress handler when the caller wants none", async () => {
    post.mockResolvedValue({ data: { file_ref: "k" } });

    await uploadAnswerFile("att-1", "q1", new File(["x"], "a.pdf"));

    expect(post.mock.calls[0][2].onUploadProgress).toBeUndefined();
  });

  it("reaches the recording upload too, not only the file one", async () => {
    post.mockResolvedValue({ data: { file_ref: "k" } });
    const seen: (number | null)[] = [];

    await uploadRecording(
      "att-1",
      "q1",
      new Blob(["x"]),
      undefined,
      (p) => seen.push(p),
    );
    fire({ loaded: 3, total: 4, progress: 0.75 });

    expect(seen).toEqual([75]);
  });
});
