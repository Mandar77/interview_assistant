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
