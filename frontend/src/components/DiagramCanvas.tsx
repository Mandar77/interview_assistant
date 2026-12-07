// frontend/src/components/DiagramCanvas.tsx
//
// A drawing surface for system-design interviews, embedding Excalidraw.
//
// This component cannot capture its own canvas: Excalidraw is loaded
// cross-origin in an iframe, so same-origin policy blocks reading its pixels
// or calling into its API. It previously declared an `onCapture` callback that
// nothing ever invoked, plus overlay copy telling the user to "click Capture
// Diagram to save" — a button that did not exist.
//
// The diagram IS still analysed: ScreenCaptureManager grabs the screen on an
// interval while recording, which includes whatever has been drawn here, and
// feeds that to the vision service. So capture belongs to that component, not
// this one, and the dead prop is gone.

interface DiagramCanvasProps {
  /** Whether ScreenCaptureManager is capturing; drives the status note. */
  autoCapture?: boolean;
  isRecording?: boolean;
}

const EXCALIDRAW_URL = "https://excalidraw.com/";

export default function DiagramCanvas({
  autoCapture = true,
  isRecording = false,
}: DiagramCanvasProps) {
  const capturingNow = autoCapture && isRecording;

  return (
    <div className="flex h-full flex-col overflow-hidden rounded-[var(--radius-panel)] bg-[var(--surface)]">
      <div className="relative flex-1">
        <iframe
          src={EXCALIDRAW_URL}
          className="h-full w-full border-0"
          title="Excalidraw diagram canvas"
          allow="clipboard-read; clipboard-write"
        />

        <div className="absolute left-4 top-4 max-w-xs rounded-[var(--radius-panel)] border border-[var(--border)] bg-[var(--surface)]/95 px-4 py-3 text-sm shadow-[var(--shadow-md)] backdrop-blur-sm">
          <p className="font-medium text-[var(--text)]">Draw your design</p>
          <ul className="mt-1.5 space-y-1 text-xs text-[var(--text-secondary)]">
            <li>Sketch the architecture using the tools on the left.</li>
            <li>Talk through it while you draw — your narration is scored.</li>
          </ul>
          {capturingNow && (
            <p className="mt-2 flex items-center gap-1.5 border-t border-[var(--border)] pt-2 text-xs text-[var(--text-muted)]">
              <span className="h-1.5 w-1.5 rounded-[var(--radius-pill)] bg-[var(--error)]" aria-hidden />
              Screen capture is running — your diagram is being analysed as you draw.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
