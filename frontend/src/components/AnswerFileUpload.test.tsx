/**
 * AnswerFileUpload — the candidate half of a file-upload question.
 * Location: frontend/src/components/AnswerFileUpload.test.tsx
 *
 * `file_upload` was a question type nothing could author, nothing rendered
 * and nothing scored. The failures worth asserting are the ones that lose a
 * candidate's work without telling them: an upload that fails while the UI
 * says it succeeded, and an oversized file sent anyway so the refusal
 * arrives as a generic error after the wait.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const { uploadAnswerFile } = vi.hoisted(() => ({ uploadAnswerFile: vi.fn() }));
vi.mock("../api/recordings", () => ({ uploadAnswerFile, fetchPlayback: vi.fn() }));

import AnswerFileUpload from "./AnswerFileUpload";

function pick(bytes: number, name = "answer.pdf") {
  return new File([new Uint8Array(bytes)], name, { type: "application/pdf" });
}

function renderUploader(onStored = vi.fn()) {
  render(
    <AnswerFileUpload attemptId="att-1" questionId="q1" onStored={onStored} />,
  );
  return onStored;
}

beforeEach(() => {
  uploadAnswerFile.mockReset();
});

describe("uploading an answer", () => {
  it("sends the file and reports the stored reference", async () => {
    uploadAnswerFile.mockResolvedValue({
      file_ref: "attempts/att-1/files/q1.pdf",
      filename: "answer.pdf",
    });
    const user = userEvent.setup();
    const onStored = renderUploader();

    await user.upload(screen.getByTestId("answer-file-input"), pick(1024));

    await waitFor(() => expect(uploadAnswerFile).toHaveBeenCalledTimes(1));
    expect(onStored).toHaveBeenCalledWith("attempts/att-1/files/q1.pdf", "answer.pdf");
    expect(await screen.findByText(/Uploaded: answer\.pdf/)).toBeInTheDocument();
  });

  it("says plainly that it is read by a person, not scored", async () => {
    renderUploader();
    expect(screen.getByText(/not auto-scored/i)).toBeInTheDocument();
  });
});

describe("saying how far along it is", () => {
  /**
   * A 10 MB file on a slow connection used to show a spinner and the word
   * "Uploading…" for however long it took, which is indistinguishable from
   * a request that has died. These assert the three things a candidate needs
   * to tell those apart: that the number moves, that it stops claiming to
   * know once the bytes are gone, and that it never invents one.
   */

  /** Hold the upload open and hand back its progress callback. */
  function heldUpload() {
    let report!: (p: number | null) => void;
    let finish!: () => void;
    uploadAnswerFile.mockImplementation(
      (_a: string, _q: string, file: File, onProgress: (p: number | null) => void) => {
        report = onProgress;
        return new Promise((resolve) => {
          finish = () => resolve({ file_ref: "k", filename: file.name });
        });
      },
    );
    return {
      report: (p: number | null) => act(() => report(p)),
      finish: () => act(() => finish()),
    };
  }

  it("counts up as the bytes go out", async () => {
    const held = heldUpload();
    const user = userEvent.setup();
    renderUploader();

    await user.upload(screen.getByTestId("answer-file-input"), pick(1024));
    await screen.findByText("Uploading… 0%");

    held.report(42);
    expect(screen.getByText("Uploading… 42%")).toBeInTheDocument();
  });

  it("grows the rail on the button to match", async () => {
    const held = heldUpload();
    const user = userEvent.setup();
    renderUploader();

    await user.upload(screen.getByTestId("answer-file-input"), pick(1024));
    held.report(42);

    expect(screen.getByTestId("button-progress")).toHaveStyle({ width: "42%" });
  });

  it("stops claiming to know once the bytes are all sent", async () => {
    // 100% is not done: the server is still writing to the bucket. A bar
    // parked at full while that happens is the most common lie in an upload
    // UI, and the one a candidate reads as "it has hung".
    const held = heldUpload();
    const user = userEvent.setup();
    renderUploader();

    await user.upload(screen.getByTestId("answer-file-input"), pick(1024));
    held.report(100);

    expect(screen.getByText("Saving…")).toBeInTheDocument();
    expect(screen.queryByText(/Uploading…/)).not.toBeInTheDocument();
  });

  it("shows a plain spinner when the browser cannot say how big the body is", async () => {
    const held = heldUpload();
    const user = userEvent.setup();
    renderUploader();

    await user.upload(screen.getByTestId("answer-file-input"), pick(1024));
    held.report(null);

    expect(screen.getByText("Uploading…")).toBeInTheDocument();
    expect(screen.queryByTestId("button-progress")).not.toBeInTheDocument();
  });

  it("stops reporting progress once the upload has finished", async () => {
    const held = heldUpload();
    const user = userEvent.setup();
    renderUploader();

    await user.upload(screen.getByTestId("answer-file-input"), pick(1024));
    held.report(100);
    held.finish();

    expect(await screen.findByText(/Uploaded: answer\.pdf/)).toBeInTheDocument();
    expect(screen.queryByText("Saving…")).not.toBeInTheDocument();
    expect(screen.queryByTestId("button-progress")).not.toBeInTheDocument();
  });
});

describe("when it goes wrong", () => {
  it("does not claim the file was uploaded when it was not", async () => {
    uploadAnswerFile.mockRejectedValue(new Error("502"));
    const user = userEvent.setup();
    const onStored = renderUploader();

    await user.upload(screen.getByTestId("answer-file-input"), pick(1024));

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByText(/Uploaded:/)).not.toBeInTheDocument();
    expect(onStored).not.toHaveBeenCalled();
  });

  it("shows the server's own refusal, which names the accepted types", async () => {
    uploadAnswerFile.mockRejectedValue({
      response: { data: { detail: "That file type is not accepted. Upload a PDF, a zip…" } },
    });
    const user = userEvent.setup();
    renderUploader();

    await user.upload(screen.getByTestId("answer-file-input"), pick(512));

    expect(await screen.findByRole("alert")).toHaveTextContent(/not accepted/i);
  });

  it("refuses an oversized file before sending it", async () => {
    // Otherwise the candidate waits for an upload that was always going to
    // be refused, and the refusal reads as a server problem.
    const user = userEvent.setup();
    renderUploader();

    await user.upload(
      screen.getByTestId("answer-file-input"),
      pick(11 * 1024 * 1024, "huge.pdf"),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(/over the 10 MB limit/i);
    expect(uploadAnswerFile).not.toHaveBeenCalled();
  });
});
