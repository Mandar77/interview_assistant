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
import { render, screen, waitFor } from "@testing-library/react";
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
