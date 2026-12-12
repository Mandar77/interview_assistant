# CodeQL triage

CodeQL reports **66 open alerts** on `main`. Most are false positives with a
single shared cause, and this file says which are which — because a security
report nobody has triaged is indistinguishable from one nobody has read.

## Found real, and fixed

These were genuine. CodeQL earned its place on its first run.

| Rule | Where | What it actually was |
|---|---|---|
| `py/polynomial-redos` | `utils/untrusted_text.py` | **A ReDoS I had just written.** The prompt-injection neutraliser backtracked quadratically on attacker-controlled input: 0.4 ms at 2.4 KB → 15.6 ms at 19 KB. Replaced with linear matching; now 0.43 ms at 77 KB. |
| `js/bad-tag-filter` | `scripts/check-csp-hash.mjs` | `/<script>/` missed `<SCRIPT>`, then `</script\s*>` missed `</script bar>`. HTML5 allows attributes in an end tag. |
| `py/path-injection` | `session_store`, `vision_service`, `culture_service` | **Real arbitrary file write.** Fixed — see below for why the alerts persist. |
| `py/stack-trace-exposure` | `app.py` `/readyz` | Surfaced the message of *any* exception, including library exceptions carrying filesystem paths. Now allow-listed. |

## Open, and why

### `py/path-injection` (13) — fixed in code, not recognised by the analyser

The vulnerability was real and is gone. Paths now go through
`utils/safe_paths.py`, which:

1. allow-lists the identifier (`[A-Za-z0-9_-]{1,128}`),
2. applies `os.path.basename`,
3. verifies containment with `os.path.realpath` + `os.path.commonpath`.

Proven by 20 assertions in `backend/tests/test_path_traversal.py`, including
the absolute-path case where `pathlib`'s `/` **discards the base entirely**, a
null byte, a newline, and a shared-prefix sibling directory.

CodeQL still reports the call sites because it does not model `safe_path_in`
as a sanitiser — taint flows through the function's return value. Closing
these properly needs a custom sanitiser model, not a code change.

### `py/log-injection` (42) and `js/log-injection` (1)

`redact()` in `utils/observability.py` now strips every control character
before a message is formatted, so a newline cannot forge a log entry. The JSON
formatter escaped them already, so production was never forgeable.

Same reason as above: the sanitiser is ours and the analyser does not know it.

### `py/full-ssrf` and `py/partial-ssrf` (2)

- `safe_fetch.py` — flagged on the `client.get()` **one line below**
  `assert_safe_url()`. 21 tests cover it, including the redirect-to-metadata
  bypass.
- `sql_repository.py` — the host comes from settings; only query values are
  user-supplied and every one is `quote(..., safe="")`-encoded. Verified:
  `x&limit=9999` becomes `x%26limit%3D9999`.

### `py/weak-sensitive-data-hashing` (1)

`hashlib.sha1` in `password_policy.py`. **Not** password hashing — that is
Argon2id in `auth_service/security.py`. This is the wire format Have I Been
Pwned's range API requires: send five hex characters, match suffixes locally.
The digest never leaves the process. A stronger hash would not work, because
the service indexes SHA-1.

### `py/incomplete-url-substring-sanitization` (2)

Both in test files, where `"evil.example.com" in url` is mock-transport
routing rather than sanitisation.

### `py/stack-trace-exposure` — traced, and two were real

These were listed here as owed a look. They have now had one, and the data
flow resolved to three distinct sources rather than four separate bugs:

- **`mailer.py` returned `"error": str(e)`** in its delivery record, and that
  dict is handed to the caller verbatim by three routes (two in
  `comms_service`, one in `ats_service`). An SMTP failure carries the server
  hostname, the provider's error body, sometimes a credentials path. **Real,
  fixed** — the record now carries "Delivery failed." and a request id.
- **The question-generation SSE stream yielded `"message": str(e)`.** Streamed
  to the browser is as exposed as any response body; it just arrives over
  SSE. **Real, fixed** the same way.
- **`/readyz` in `app.py`** is the deliberate allow-listed case described
  above: only exceptions this service authored keep their message. CodeQL
  still reports it because `str(exc)` appears on that branch. Reviewed and
  intended.

## What to do with this

The honest options, in order of preference:

1. **Dismiss the false positives in the Security tab** with the reasons above.
   One click each; the justification is already in the code comments.
2. **Write sanitiser models** so CodeQL recognises `safe_path_in` and
   `redact`. Correct, and more work than the noise currently costs.
3. Leave them. Workable only if someone actually re-reads this file when the
   count changes — which is the failure mode that makes scanners useless.

CodeQL is deliberately **not** a required merge check. The three required
checks are Backend, Frontend and Secret scan. A gate that fires on judgement
calls gets routed around within a week.

---

## Update, 11 December 2026 — the count moved to 65, and one alert was real

Two lessons, recorded because both were mistakes in how this document was
being used rather than in the code.

**The count is not stable, and "no new alerts" cannot be checked immediately
after a merge.** I reported "zero new alerts" for a change while CodeQL had
not yet re-analysed the merged result. Four alerts appeared afterwards. Check
the count on `main` after the scan completes, not on the PR.

**Re-analysis attributes old lines to new taint paths.** Two of the four new
`py/log-injection` alerts point at `logger.info` lines that have not changed
in months (`question_service/routes.py:295`,
`evaluation_service/routes.py:211`). They appeared because new code brought
fresh taint into those modules. An alert on an unchanged line is not evidence
the line was always wrong, and it is not evidence it is newly wrong either.

### `py/log-injection` x3 — false positive, and the sanitiser was half-installed

`JsonFormatter.format` calls `redact(record.getMessage())`. `getMessage()`
performs the `%`-interpolation, so the fully interpolated message — including
any user-controlled id — passes through `redact`, which strips `\r\n`, the
C0 controls, `\x7f` and U+2028/U+2029. CodeQL cannot see this because the
sanitiser runs in the formatter, not at the call site. Same class as the
sixty already triaged here.

**But checking it properly turned up a real gap.** `redact` ran only in the
JSON formatter. Local runs use `json_logs=False`, which installed a plain
`logging.Formatter` with no redaction at all — so a crafted identifier could
forge a log line in a developer's terminal, and a token echoed into a message
was printed in full. Low severity on its own; the problem is the asymmetry.
"The sanitiser only runs in production" means the behaviour being reasoned
about in this document was not the behaviour anyone was exercising while
developing. Fixed: `ReadableFormatter` applies the same `redact`, with a
regression test.

### `js/missing-origin-check` — false positive, guarded anyway

`pyodideRunner.worker.ts` handles `self.onmessage` without checking
`event.origin`. The rule is written for `window.addEventListener("message")`,
where any document can post to any other. A **dedicated** worker is not that:
its only message port belongs to the script that constructed it, obtaining a
reference requires same-origin script access, and `event.origin` is empty by
specification. There is no cross-origin sender to check against.

A shape guard was added regardless — not to satisfy the rule, but because
without it a malformed message reaches Pyodide as `undefined` and fails as an
opaque interpreter error instead of a legible one.

---

## Update, 12 December 2026 — 69 alerts, and the lag bit again

The count moved 65 -> 69. Three of the new ones are in `assist_service`,
from a change merged before CodeQL had re-analysed it. That is the second
time in two days that "no new alerts" was reported too early. The lesson
from the previous update stands and is now load-bearing: **the count on a
PR is not the count after the merge.** Check `main` once the scan finishes.

### `py/polynomial-redos` in attribution.py — false positive, and fixed anyway

`_COMMENT = re.compile(r"(#|//).*$")`, applied to candidate code, which can
be 50 KB of whatever the candidate likes. High severity, attacker-controlled
input, exactly the shape worth taking seriously.

Measured before arguing. 50,000 `#` characters in a single line: **0.09 ms**.
Four thousand comment lines: 3.42 ms, and doubling the lines doubles the time.
Linear in both shapes, because `_normalise` runs **per line** from
`splitlines()`, so `$` always matches at end-of-string and `.*` never
backtracks. The analyser cannot see that the input is always one line.

So: a false positive. The `$` was removed regardless. `.` excludes newlines,
so greedy `.*` reaches end-of-line on its own; the expression is identical
here, unambiguously linear, and strictly more correct if anyone ever passes a
multi-line string — which is the case where `$` would fail mid-string and
backtrack, i.e. the quadratic one CodeQL was warning about. A one-character
change that removes the argument is better than winning it.

### `py/log-injection` x2 in assist_service — same class as the other sixty

`redact()` strips CR/LF, the C0 controls, `\x7f` and U+2028/U+2029 from the
fully interpolated message, and since the previous update it does so in
**both** formatters rather than only the JSON one. CodeQL cannot see a
sanitiser that runs in the formatter.

---

## Update, 12 December 2026 (second) — the defence stage, 2 new alerts

Open count before this PR: **25**, down from 69 — the backlog in this
document has been worked through.

### `py/log-injection` x2 — false positive, twice over

`proctoring_service/routes.py:612` and `:657`, both logging `req.attempt_id`
when a defence is generated and when it is graded.

Two independent reasons this is not the vulnerability the rule describes,
and the second is the stronger one:

1. **The sanitiser runs in the formatter.** Same as the forty-two already
   triaged above: `redact()` strips `\r\n`, the C0 controls, `\x7f` and
   U+2028/U+2029 from the *fully interpolated* message, in both the JSON
   formatter and the readable one. A newline cannot forge a log entry.
   CodeQL cannot see this because the sanitiser is ours and runs after the
   call site.

2. **The value already survived a primary-key lookup.** Both lines sit
   downstream of `owned_attempt()`, which fetches the attempt by this id and
   raises 404 if there is no such row. By the time either line runs, the
   string is a server-generated attempt id that exists in storage and belongs
   to the caller. There is no path by which arbitrary text reaches them.

Reaching these lines at all requires an authenticated candidate, their own
submitted attempt, and an assessment that asked for a defence.

### `py/partial-ssrf` — unchanged

`db/sql_repository.py:105`, already triaged above. Not touched by this PR.
