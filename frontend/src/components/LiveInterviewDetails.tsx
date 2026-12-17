/**
 * LiveInterviewDetails — the interview the candidate was never shown.
 * Location: frontend/src/components/LiveInterviewDetails.tsx
 *
 * `live_interview` was the last question type that existed only as an enum
 * value. Giving it a meaning turned out to be less about inventing one than
 * about surfacing something already there: an employer schedules a slot, the
 * scheduler generates a meeting link, and listing slots was employer-only.
 * The person expected to join the call could not see when it was, who it was
 * with, or how to join. The notification email is optional and off by
 * default, so frequently nobody told them at all.
 *
 * So this renders their booked slot. It is not a scheduling UI: the employer
 * picks the time, as they already did, and this is the candidate's view of
 * it. Nothing is auto-scored — a person runs the interview and scores it
 * afterwards.
 *
 * Three states, and the last two matter as much as the first: booked, not
 * booked yet, and cancelled. An absent row and a cancelled one mean
 * different things to someone deciding whether to keep an afternoon free.
 */

import { useEffect, useState } from "react";
import { CalendarClock, Video } from "lucide-react";

import { schedulerApi, type InterviewSlot } from "../api/platform";

interface Props {
  /** Shown when the slot names one, so the candidate knows who to expect. */
  questionPrompt?: string;
}

function when(slot: InterviewSlot): string {
  const start = new Date(slot.start_time);
  if (Number.isNaN(start.getTime())) return slot.start_time;
  return start.toLocaleString(undefined, {
    weekday: "long",
    day: "numeric",
    month: "long",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function LiveInterviewDetails({ questionPrompt }: Props) {
  const [slots, setSlots] = useState<InterviewSlot[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    schedulerApi
      .mySlots()
      .then((rows) => {
        if (!cancelled) setSlots(rows);
      })
      .catch(() => {
        if (!cancelled) setSlots([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const booked = (slots ?? []).filter((s) => s.status === "scheduled");
  const cancelled = (slots ?? []).filter((s) => s.status === "cancelled");

  return (
    <div className="rounded-[var(--radius-panel)] border border-[var(--border)] p-4">
      {slots === null ? (
        <p className="text-sm text-[var(--text-muted)]">Checking your schedule…</p>
      ) : booked.length === 0 ? (
        <div>
          <p className="text-sm text-[var(--text)]">Not scheduled yet.</p>
          <p className="mt-1 text-xs text-[var(--text-muted)]">
            {cancelled.length > 0
              ? "A previously booked time was cancelled. The team will be in touch with a new one."
              : "The team will book a time and it will appear here. Nothing to do now."}
          </p>
        </div>
      ) : (
        <ul className="space-y-3" data-testid="booked-interviews">
          {booked.map((slot) => (
            <li key={slot.id}>
              <p className="flex items-center gap-2 text-sm font-medium text-[var(--text)]">
                <CalendarClock size={15} aria-hidden />
                {when(slot)}
              </p>
              {slot.interviewer && (
                <p className="mt-0.5 text-xs text-[var(--text-muted)]">
                  With {slot.interviewer}
                </p>
              )}
              {slot.meeting_link && (
                <a
                  href={slot.meeting_link}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="mt-1.5 inline-flex items-center gap-1.5 text-sm text-[var(--accent)] underline"
                >
                  <Video size={14} aria-hidden />
                  Join the call
                </a>
              )}
            </li>
          ))}
        </ul>
      )}

      <p className="mt-3 text-xs text-[var(--text-muted)]">
        {questionPrompt ? `${questionPrompt}. ` : ""}
        This part is scored by the person who interviews you, not automatically.
      </p>
    </div>
  );
}
