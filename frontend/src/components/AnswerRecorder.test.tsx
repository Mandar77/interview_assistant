/**
 * AnswerRecorder — the branch `video_answer` never had.
 * Location: frontend/src/components/AnswerRecorder.test.tsx
 *
 * What is worth asserting here is the handling of the ways recording goes
 * wrong, because each one has a plausible failure that loses a candidate's
 * answer without telling them:
 *
 *  - The upload fails and the component says "recorded". The blob is gone the
 *    moment this unmounts, so a reassuring message is the one thing that must
 *    not happen.
 *  - An empty recording is uploaded, so a broken microphone becomes a stored
 *    answer of silence rather than a message saying the microphone is broken.
 *  - A blob over the cap is sent anyway and refused by the server, which the
 *    candidate sees as a generic failure.
 *
 * jsdom has no MediaRecorder and no getUserMedia; the stubs below are the
 * smallest thing that behaves like them.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const { uploadRecording, fetchPlayback } = vi.hoisted(() => ({
  uploadRecording: vi.fn(),
  fetchPlayback: vi.fn(),
}));
vi.mock("../api/recordings", () => ({ uploadRecording, fetchPlayback }));

import AnswerRecorder from "./AnswerRecorder";

/** The smallest thing that behaves like MediaRecorder. */
class FakeMediaRecorder {
  static instances: FakeMediaRecorder[] = [];
  ondataavailable: ((e: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  state = "inactive";

  constructor(public stream: unknown, public options: unknown) {
    FakeMediaRecorder.instances.push(this);
  }
  start() {
    this.state = "recording";
  }
  stop() {
    this.state = "inactive";
    this.onstop?.();
  }
  /** Hand the component a chunk, the way a real recorder would. */
  emit(blob: Blob) {
    this.ondataavailable?.({ data: blob });
  }
  static last() {
    return FakeMediaRecorder.instances[FakeMediaRecorder.instances.length - 1];
  }
}

const stopTrack = vi.fn();
let getUserMedia: ReturnType<typeof vi.fn>;

beforeEach(() => {
  FakeMediaRecorder.instances = [];
  uploadRecording.mockReset();
  fetchPlayback.mockReset();
  stopTrack.mockReset();

  (globalThis as Record<string, unknown>).MediaRecorder = FakeMediaRecorder;
  getUserMedia = vi.fn().mockResolvedValue({ getTracks: () => [{ stop: stopTrack }] });
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia },
  });
});

function renderRecorder(onStored = vi.fn()) {
  render(
    <AnswerRecorder attemptId="att-1" questionId="q1" onStored={onStored} />,
  );
  return onStored;
}

/** Record, feed it `chunk`, stop. */
async function recordOnce(user: ReturnType<typeof userEvent.setup>, chunk: Blob) {
  await user.click(screen.getByRole("button", { name: /Record answer/i }));
  await screen.findByRole("button", { name: /Stop recording/i });
  FakeMediaRecorder.last().emit(chunk);
  await user.click(screen.getByRole("button", { name: /Stop recording/i }));
}

const AUDIO = () => new Blob([new Uint8Array(1024)], { type: "audio/webm" });

describe("recording an answer", () => {
  it("uploads what was recorded and reports the stored reference", async () => {
    uploadRecording.mockResolvedValue({ file_ref: "attempts/att-1/answers/q1.webm" });
    const user = userEvent.setup();
    const onStored = renderRecorder();

    await recordOnce(user, AUDIO());

    await waitFor(() => expect(uploadRecording).toHaveBeenCalledTimes(1));
    const [attemptId, questionId, blob] = uploadRecording.mock.calls[0];
    expect(attemptId).toBe("att-1");
    expect(questionId).toBe("q1");
    expect((blob as Blob).size).toBe(1024);
    expect(onStored).toHaveBeenCalledWith("attempts/att-1/answers/q1.webm");
    expect(await screen.findByText(/Answer recorded/i)).toBeInTheDocument();
  });

  it("releases the microphone when recording stops", async () => {
    uploadRecording.mockResolvedValue({ file_ref: "r" });
    const user = userEvent.setup();
    renderRecorder();

    await recordOnce(user, AUDIO());

    // A tab that keeps the mic light on after an answer is finished reads as
    // still listening, whatever the UI says.
    await waitFor(() => expect(stopTrack).toHaveBeenCalled());
  });
});

describe("saying how far along the upload is", () => {
  it("counts up, then stops claiming to know once the bytes are gone", async () => {
    // A recorded answer runs to 25 MB. Same reasoning as the file upload:
    // the wait is long enough that a candidate needs to tell a working
    // upload from a dead one, and 100% sent is not the same as stored.
    let report!: (p: number | null) => void;
    uploadRecording.mockImplementation(
      (
        _a: string,
        _q: string,
        _blob: Blob,
        _name: string | undefined,
        onProgress: (p: number | null) => void,
      ) => {
        report = onProgress;
        return new Promise(() => {});
      },
    );
    const user = userEvent.setup();
    renderRecorder();

    await recordOnce(user, AUDIO());
    await waitFor(() => expect(uploadRecording).toHaveBeenCalledTimes(1));

    act(() => report(0));
    expect(screen.getByText("Uploading… 0%")).toBeInTheDocument();

    act(() => report(60));
    expect(screen.getByText("Uploading… 60%")).toBeInTheDocument();
    expect(screen.getByTestId("button-progress")).toHaveStyle({ width: "60%" });

    act(() => report(100));
    expect(screen.getByText("Saving…")).toBeInTheDocument();
  });
});

describe("when it goes wrong", () => {
  it("does not claim the answer was saved when the upload failed", async () => {
    uploadRecording.mockRejectedValue(new Error("502"));
    const user = userEvent.setup();
    const onStored = renderRecorder();

    await recordOnce(user, AUDIO());

    expect(await screen.findByRole("alert")).toHaveTextContent(/could not be uploaded/i);
    expect(screen.queryByText(/Answer recorded/i)).not.toBeInTheDocument();
    expect(onStored).not.toHaveBeenCalled();
  });

  it("says a failed upload has to be recorded again", async () => {
    // The blob does not survive this component. Telling someone to "retry"
    // without saying re-record would be telling them to press a button that
    // is not there.
    uploadRecording.mockRejectedValue(new Error("502"));
    const user = userEvent.setup();
    renderRecorder();

    await recordOnce(user, AUDIO());

    expect(await screen.findByRole("alert")).toHaveTextContent(/record it again/i);
  });

  it("refuses an empty recording rather than storing silence", async () => {
    const user = userEvent.setup();
    const onStored = renderRecorder();

    await recordOnce(user, new Blob([], { type: "audio/webm" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/microphone/i);
    expect(uploadRecording).not.toHaveBeenCalled();
    expect(onStored).not.toHaveBeenCalled();
  });

  it("refuses a recording over the size cap before sending it", async () => {
    const user = userEvent.setup();
    renderRecorder();

    // 26 MB, just past the 25 MB the server accepts.
    await recordOnce(user, new Blob([new Uint8Array(26 * 1024 * 1024)], { type: "audio/webm" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/shorter answer/i);
    expect(uploadRecording).not.toHaveBeenCalled();
  });

  it("explains a refused microphone instead of failing silently", async () => {
    getUserMedia.mockRejectedValue(new Error("NotAllowedError"));
    const user = userEvent.setup();
    renderRecorder();

    await user.click(screen.getByRole("button", { name: /Record answer/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/Microphone access was refused/i);
  });
});

describe("after it is stored", () => {
  it("offers playback and plays what the server returns", async () => {
    uploadRecording.mockResolvedValue({ file_ref: "r" });
    fetchPlayback.mockResolvedValue({ url: "blob:playback-1", release: vi.fn() });
    const user = userEvent.setup();
    renderRecorder();

    await recordOnce(user, AUDIO());
    await user.click(await screen.findByRole("button", { name: /Play it back/i }));

    const audio = await screen.findByTestId("playback");
    expect(audio).toHaveAttribute("src", "blob:playback-1");
  });

  it("says plainly that it records audio rather than video", async () => {
    renderRecorder();
    // The question type is called video_answer. Letting someone believe they
    // are on camera when they are not is the kind of thing that is only
    // discovered afterwards.
    expect(screen.getByText(/records audio, not video/i)).toBeInTheDocument();
  });
});
