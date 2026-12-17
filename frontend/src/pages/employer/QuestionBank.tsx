/**
 * QuestionBank — pick a question out of the library, or put one in.
 * Location: frontend/src/pages/employer/QuestionBank.tsx
 *
 * Questions only ever existed inside an assessment. The one way to reuse
 * anything was save-as-template, which copies a WHOLE assessment — so
 * borrowing one good coding question meant taking its proctoring settings,
 * its other four questions and its title along with it, then deleting the
 * parts you did not want.
 *
 * Three things this screen is careful about
 * -----------------------------------------
 * **The tag list does not shrink as you filter.** It is drawn from the whole
 * bank, so it can widen a search that has gone too narrow rather than only
 * confirming the one you already made. A filter UI that only ever offers you
 * what you already found is a dead end dressed as a control.
 *
 * **Unlabelled is shown as unlabelled.** A question nobody rated says so
 * rather than being quietly filed under "medium". The backend refuses to
 * guess a difficulty and this refuses to draw one.
 *
 * **Adding takes a copy, and the screen says so.** Editing the library entry
 * afterwards does not reach back into an assessment already sent out, which
 * is the behaviour an author would otherwise have to discover by being
 * surprised by it.
 */

import { useCallback, useEffect, useState } from "react";
import { Library, Plus, Search, Trash2 } from "lucide-react";

import {
  assessmentApi,
  type Assessment,
  type BankListing,
  type BankQuestion,
} from "../../api/platform";
import { Badge, Button, Input, Modal, Select, Skeleton } from "../../ui";
import { useSkeletonHandoff } from "../../ui/useSkeletonHandoff";

const DIFFICULTY_TONE: Record<string, "success" | "warning" | "error"> = {
  easy: "success",
  medium: "warning",
  hard: "error",
};

export default function QuestionBank({
  open,
  onClose,
  assessmentId,
  sectionId,
  onAdded,
}: {
  open: boolean;
  onClose: () => void;
  assessmentId: string;
  /** Add into this section; a new one is created when absent. */
  sectionId?: string;
  onAdded: (assessment: Assessment) => void;
}) {
  const [listing, setListing] = useState<BankListing | null>(null);
  const [loading, setLoading] = useState(false);
  const handoff = useSkeletonHandoff(loading);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [difficulty, setDifficulty] = useState("");
  const [busyId, setBusyId] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setListing(
        await assessmentApi.bank({
          q: query.trim() || undefined,
          tags: tags.length ? tags.join(",") : undefined,
          difficulty: difficulty || undefined,
        }),
      );
    } catch {
      setError("Could not load the question bank.");
    } finally {
      setLoading(false);
    }
  }, [query, tags, difficulty]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const add = async (question: BankQuestion) => {
    setBusyId(question.id);
    setError("");
    try {
      onAdded(await assessmentApi.addFromBank(assessmentId, question.id, sectionId));
      onClose();
    } catch {
      setError("Could not add that question.");
    } finally {
      setBusyId("");
    }
  };

  const remove = async (question: BankQuestion) => {
    setBusyId(question.id);
    try {
      await assessmentApi.deleteFromBank(question.id);
      await load();
    } catch {
      setError("Could not remove that question.");
    } finally {
      setBusyId("");
    }
  };

  const toggleTag = (tag: string) =>
    setTags((prev) => (prev.includes(tag) ? prev.filter((t) => t !== tag) : [...prev, tag]));

  return (
    <Modal open={open} onClose={onClose} size="lg" title="Question bank">
      <div className="space-y-4" data-testid="question-bank">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-56 flex-1">
            <Search
              size={14}
              className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-muted)]"
              aria-hidden
            />
            <Input
              aria-label="Search the bank"
              className="pl-8"
              placeholder="Search titles, prompts and tags…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <Select
            aria-label="Difficulty"
            value={difficulty}
            onChange={(e) => setDifficulty(e.target.value)}
            className="w-auto"
          >
            <option value="">Any difficulty</option>
            <option value="easy">Easy</option>
            <option value="medium">Medium</option>
            <option value="hard">Hard</option>
          </Select>
        </div>

        {/* Every tag in the bank, not just the ones surviving the current
            filter — so this can widen a search as well as narrow one. */}
        {listing && listing.tags.length > 0 && (
          <div className="flex flex-wrap gap-1.5" data-testid="bank-tags">
            {listing.tags.map(({ tag, count }) => {
              const picked = tags.includes(tag);
              return (
                <button
                  key={tag}
                  type="button"
                  aria-pressed={picked}
                  onClick={() => toggleTag(tag)}
                  className={
                    picked
                      ? "rounded-[var(--radius-pill)] border border-[var(--accent)] bg-[var(--accent-soft)] px-2.5 py-1 text-xs text-[var(--accent-on-soft)] transition-[background-color,border-color,color]"
                      : "rounded-[var(--radius-pill)] border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1 text-xs text-[var(--text-muted)] transition-[background-color,border-color,color] hover:border-[var(--border-strong)]"
                  }
                >
                  {tag}
                  <span className="ml-1 text-[var(--text-disabled)]">{count}</span>
                </button>
              );
            })}
          </div>
        )}

        {tags.length > 0 && (
          <p className="text-xs text-[var(--text-muted)]">
            {/* Said out loud because the alternative reading — "any of these"
                — is the one people assume, and it is the opposite. */}
            Showing questions tagged with all of: {tags.join(", ")}.{" "}
            <button
              type="button"
              className="underline hover:text-[var(--text)]"
              onClick={() => setTags([])}
            >
              Clear
            </button>
          </p>
        )}

        {error && (
          <p className="text-sm text-[var(--error)]" role="alert">
            {error}
          </p>
        )}

        {handoff.pending ? (
          handoff.placeholder && (
            <div className="space-y-2">
              <Skeleton className="h-16" />
              <Skeleton className="h-16" />
            </div>
          )
        ) : !listing || listing.questions.length === 0 ? (
          <p className="py-8 text-center text-sm text-[var(--text-muted)]">
            {listing && listing.total > 0
              ? "No question in the bank matches those filters. Remove a tag or clear the search."
              : "The bank is empty."}
          </p>
        ) : (
          <ul className="divide-y divide-[var(--border)]" data-testid="bank-results">
            {listing.questions.map((question) => (
              <li key={question.id} className="flex items-start gap-3 py-3">
                <div className="min-w-0 flex-1">
                  <div className="mb-1 flex flex-wrap items-center gap-1.5">
                    <span className="text-sm font-medium text-[var(--text)]">
                      {question.title}
                    </span>
                    <Badge tone="accent">{question.type}</Badge>
                    {question.difficulty ? (
                      <Badge tone={DIFFICULTY_TONE[question.difficulty] ?? "neutral"}>
                        {question.difficulty}
                      </Badge>
                    ) : (
                      // Not quietly filed under "medium". Nobody said.
                      <span className="text-xs text-[var(--text-muted)]">unrated</span>
                    )}
                    {question.built_in && (
                      <span className="text-xs text-[var(--text-muted)]">built-in</span>
                    )}
                  </div>
                  <p className="line-clamp-2 text-xs leading-relaxed text-[var(--text-muted)]">
                    {question.prompt}
                  </p>
                  {question.tags.length > 0 && (
                    <p className="mt-1 text-xs text-[var(--text-disabled)]">
                      {question.tags.join(" · ")}
                    </p>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <Button
                    size="sm"
                    onClick={() => add(question)}
                    loading={busyId === question.id}
                    leftIcon={<Plus size={14} />}
                  >
                    Add
                  </Button>
                  {!question.built_in && (
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={`Remove ${question.title} from the bank`}
                      onClick={() => remove(question)}
                      disabled={busyId === question.id}
                    >
                      <Trash2 size={14} />
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}

        <p className="flex items-start gap-2 text-xs leading-relaxed text-[var(--text-muted)]">
          <Library size={13} className="mt-0.5 shrink-0" aria-hidden />
          Adding takes a copy. Editing the question here afterwards will not change an
          assessment you already built from it.
        </p>
      </div>
    </Modal>
  );
}
