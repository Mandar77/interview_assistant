/**
 * Privacy policy and terms.
 * Location: frontend/src/pages/LegalPage.tsx
 *
 * There were none, on a product that turns on a camera, a microphone and
 * screen capture. That is not a formality gap -- those are the data classes
 * that make a privacy notice legally load-bearing rather than decorative.
 *
 * Written from what the code actually does, not from a template. Where the
 * honest answer is unflattering -- free-tier hosting, data processed by Google
 * and Groq, no deletion guarantee from their logs -- it says so, because a
 * privacy policy that overclaims is worse than none: it is a false statement
 * about personal data rather than a missing one.
 *
 * Both documents live in one component because they share a layout and are
 * read in the same sitting. The route decides which is shown.
 */
import { ArrowLeft } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

import { BrandMark } from "../ui/AppShell";

const UPDATED = "7 December 2026";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mt-8">
      <h2 className="text-lg font-semibold text-[var(--text)]">{title}</h2>
      <div className="measure mt-2 space-y-3 text-sm leading-relaxed text-[var(--text-secondary)]">
        {children}
      </div>
    </section>
  );
}

function Privacy() {
  return (
    <>
      <Section title="What this is">
        <p>
          Interview Assistant is a personal project that generates mock interview questions
          from a job description and scores the answers. It is not a company. There is one
          maintainer and no support organisation, which is relevant to everything below.
        </p>
      </Section>

      <Section title="What is collected">
        <p>Only what a feature you used needs:</p>
        <ul className="list-disc space-y-1.5 pl-5">
          <li>
            <b>Account details</b> — email, username, an optional display name, and a
            password stored as a bcrypt hash. The password itself is never stored.
          </li>
          <li>
            <b>Job descriptions you paste</b>, which are sent to a language model to
            generate questions.
          </li>
          <li>
            <b>Microphone audio</b>, while a practice session is running, to transcribe
            what you said and measure pace, pauses and filler words.
          </li>
          <li>
            <b>Camera frames</b>, if you enable body-language analysis, to estimate eye
            contact, posture and gesture rates.
          </li>
          <li>
            <b>Screen captures</b>, during system-design questions, so a diagram you draw
            can be described and critiqued.
          </li>
          <li>
            <b>Scores and feedback</b> produced by the five evaluation engines, plus
            proctoring events if you took an assessment an employer assigned.
          </li>
        </ul>
      </Section>

      <Section title="What is kept, and what is not">
        <p>
          <b>Audio, camera frames and screen captures are not stored.</b> They are
          analysed and discarded. What persists is the derived result — a transcript, a
          score, an event like “looked away”. This is a deliberate design choice, not a
          promise about a storage product: the code has nowhere to put them, because
          there is no object storage in this stack.
        </p>
        <p>
          Accounts, assessments, attempts, scores and proctoring events are stored in a
          database and persist until you delete them.
        </p>
      </Section>

      <Section title="Who else sees it">
        <p>
          Processing is done by third parties on their free tiers, and their terms apply
          to the data they receive:
        </p>
        <ul className="list-disc space-y-1.5 pl-5">
          <li>
            <b>Google (Gemini)</b> — receives job descriptions, questions and your answers
            in order to generate and score them.
          </li>
          <li>
            <b>Groq</b> — receives session audio in order to transcribe it.
          </li>
          <li>
            <b>Render</b> and <b>Cloudflare</b> — host the API and the site, and see
            request metadata including your IP address.
          </li>
          <li>
            <b>Supabase</b> — stores the database.
          </li>
        </ul>
        <p>
          Nothing is sold, and nothing is shared for advertising. If an employer assigned
          you an assessment, that employer sees your results — that is the purpose of the
          assessment.
        </p>
        <p>
          Being straight about a limit: deleting your account removes your data from this
          service. It does not reach into those providers' own operational logs, which are
          governed by their retention policies and not by this one.
        </p>
      </Section>

      <Section title="Your choices">
        <ul className="list-disc space-y-1.5 pl-5">
          <li>
            <b>Camera and microphone are opt-in</b> per session, enforced by the browser's
            own permission prompt. Declining disables those engines and leaves the rest
            working.
          </li>
          <li>
            <b>Export everything</b> held about you as JSON, and{" "}
            <b>delete your account</b> and personal records, from{" "}
            <Link to="/account" className="text-[var(--link)] underline underline-offset-2">
              Account and data
            </Link>{" "}
            while signed in. The same two things are{" "}
            <code className="rounded-[var(--radius-control)] bg-[var(--surface-3)] px-1 py-0.5 text-xs">
              GET /api/v1/auth/me/export
            </code>{" "}
            and{" "}
            <code className="rounded-[var(--radius-control)] bg-[var(--surface-3)] px-1 py-0.5 text-xs">
              DELETE /api/v1/auth/me
            </code>{" "}
            if you would rather call the API yourself.
          </li>
        </ul>
        <p>
          Employer accounts cannot self-delete, because assessments belong to the
          organisation rather than to the person who created them and removing the account
          would orphan other people's records.
        </p>
      </Section>

      <Section title="Cookies">
        <p>
          None for tracking, and no analytics. The site stores two things in your browser:
          your light/dark preference, and your session token so you stay signed in. Both
          are local to your browser and neither is sent anywhere except this app's own API.
        </p>
      </Section>

      <Section title="Security, honestly stated">
        <p>
          Traffic is encrypted with TLS, passwords are hashed with bcrypt, and access is
          checked per record rather than per endpoint. The known limitations are published
          in{" "}
          <a
            className="text-[var(--accent)] underline underline-offset-2"
            href="https://github.com/Mandar77/interview_assistant/blob/main/SECURITY.md"
            target="_blank"
            rel="noreferrer noopener"
          >
            SECURITY.md
          </a>{" "}
          rather than left for you to discover. There is no multi-factor authentication
          yet, which is why the minimum password length is 15 characters.
        </p>
      </Section>

      <Section title="Children">
        <p>
          Not intended for anyone under 16, and no account should be created for one.
        </p>
      </Section>

      <Section title="Contact">
        <p>
          Questions, data requests and security reports:{" "}
          <a
            className="text-[var(--accent)] underline underline-offset-2"
            href="https://github.com/Mandar77/interview_assistant/issues"
            target="_blank"
            rel="noreferrer noopener"
          >
            open an issue
          </a>
          , or a private advisory for anything security related.
        </p>
      </Section>
    </>
  );
}

function Terms() {
  return (
    <>
      <Section title="What you are agreeing to">
        <p>
          Interview Assistant is provided free, as a personal project, with no warranty and
          no service level. It may be slow, change without notice, or go offline. Do not
          rely on it for anything that matters on a deadline.
        </p>
      </Section>

      <Section title="Use it for its purpose">
        <p>Reasonable use, stated plainly. Do not:</p>
        <ul className="list-disc space-y-1.5 pl-5">
          <li>
            Script it to burn the shared free-tier model quota. The practice endpoints are
            open so the demo works without signup; they are rate limited, and the limits
            exist to keep the service usable for everyone else.
          </li>
          <li>Upload someone else's personal data as a job description or an answer.</li>
          <li>
            Attempt to reach another user's records. Access is checked per record and
            attempts are logged.
          </li>
          <li>Use it to misrepresent a real person in a real hiring process.</li>
        </ul>
      </Section>

      <Section title="Scores are not a verdict">
        <p>
          The five engines are heuristics on top of a language model. They are useful for
          practice and for comparing your own attempts over time. They are not a
          measurement of competence, and they should not be the basis of a hiring decision
          on their own. The product deliberately refuses to combine them into a single
          number, because a single number invites exactly that misuse.
        </p>
      </Section>

      <Section title="Your content">
        <p>
          What you paste and record stays yours. You grant only what is needed to run the
          service: processing your input to produce questions, transcripts and scores. No
          other use is made of it.
        </p>
      </Section>

      <Section title="Ending it">
        <p>
          Delete your account whenever you like; see the privacy notice for how. Accounts
          may be suspended for the behaviour listed above. The service itself may be
          discontinued — if that happens, export your data first.
        </p>
      </Section>

      <Section title="Liability">
        <p>
          Provided “as is”. To the maximum extent the law allows, the maintainer is not
          liable for any loss arising from its use, including a missed opportunity,
          interview outcome or lost data. If your jurisdiction does not allow that
          exclusion, liability is limited to what you paid, which is nothing.
        </p>
      </Section>
    </>
  );
}

export default function LegalPage() {
  const { pathname } = useLocation();
  const isTerms = pathname.includes("terms");

  return (
    <div className="min-h-dvh bg-[var(--background)]">
      <header className="mx-auto flex h-16 max-w-3xl items-center justify-between px-6">
        <Link to="/" className="flex items-center gap-2.5">
          <BrandMark size={26} />
          <span className="sr-only whitespace-nowrap text-base font-semibold tracking-tight text-[var(--text)] sm:not-sr-only">
            Interview Assistant
          </span>
        </Link>
        <Link
          to="/"
          className="inline-flex items-center gap-1.5 rounded-[var(--radius-control)] px-2.5 py-1.5 text-sm text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-3)] hover:text-[var(--text)]"
        >
          <ArrowLeft size={15} aria-hidden /> Back
        </Link>
      </header>

      <main className="mx-auto max-w-3xl px-6 pb-24">
        <h1 className="mt-6 text-2xl font-semibold text-[var(--text)]">
          {isTerms ? "Terms of use" : "Privacy notice"}
        </h1>
        <p className="mt-1.5 text-sm text-[var(--text-muted)]">Last updated {UPDATED}</p>

        {isTerms ? <Terms /> : <Privacy />}

        <nav className="mt-12 flex gap-4 border-t border-[var(--border)] pt-6 text-sm">
          <Link
            className="text-[var(--accent)] underline underline-offset-2"
            to={isTerms ? "/privacy" : "/terms"}
          >
            {isTerms ? "Privacy notice" : "Terms of use"}
          </Link>
          <Link className="text-[var(--text-muted)] hover:text-[var(--text)]" to="/">
            Home
          </Link>
        </nav>
      </main>
    </div>
  );
}
