"""
How much of a submission came from the assistant.
Location: backend/services/assist_service/attribution.py

"They used AI" is not a finding in 2026; nearly everyone does, and the
assessment permits it. The question a recruiter can actually act on is how
much of what was submitted the candidate wrote, and -- via the grounded
defence grader -- whether they can account for the rest.

So this reports a share, not a verdict, and it is deliberately a dumb
measure: normalised line overlap between the code the agent produced and the
code that was submitted. No AST, no embeddings, no classifier.

Why dumb on purpose
-------------------
There is no reliable detector of AI-written code, and a measure that looks
clever invites being read as certain. This one is auditable in a sentence --
"these lines appear in both" -- so a reviewer can check it against the
transcript themselves, which is the standard the rest of this codebase holds
flags to.

What it cannot tell you, stated here because the number will be shown to
someone making a hiring decision:

* A candidate who read the agent's code, understood it and typed it out
  scores the same as one who pasted it blind. Distinguishing those two is the
  defence grader's job, not this one's.
* Convergent lines inflate it. `for i, n in enumerate(nums):` is what that
  line looks like whoever writes it, and short boilerplate-heavy solutions
  will overlap more than long distinctive ones.
* Whitespace, comments and renamed variables deflate it: paste the agent's
  code and rename one variable per line and the share drops.

It is a conversation starter for a reviewer, not evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, List

#: Lines shorter than this are ignored on both sides. "}" and "return" and
#: "else:" match between any two programs and would put a floor under every
#: score that has nothing to do with provenance.
MIN_SIGNIFICANT_CHARS = 8

# No `$`, on purpose.
#
# CodeQL flagged `(#|//).*$` as py/polynomial-redos over attacker-controlled
# input, which this is: candidate code, up to 50 KB. Measured, it was linear
# -- 50,000 "#" in one line takes 0.09 ms -- because _normalise runs per line
# from splitlines(), so `$` always matches at end-of-string and `.*` never
# backtracks. The analyser cannot see that the input is always a single line.
#
# The alert is therefore a false positive, and the `$` is still worth
# removing: `.` excludes newlines so greedy `.*` reaches end-of-line on its
# own, which makes this identical here, unambiguously linear, and strictly
# more correct if anyone ever passes a multi-line string -- where `$` would
# fail mid-string and backtrack, which is exactly the quadratic case.
_COMMENT = re.compile(r"(#|//).*")
_WS = re.compile(r"\s+")


@dataclass
class Attribution:
    #: 0.0-1.0 share of the submission's significant lines also seen in agent
    #: output. None when there is nothing to compare.
    agent_share: float | None
    submitted_lines: int
    matched_lines: int
    agent_turns: int
    #: The matching lines themselves, so a reviewer can look rather than trust.
    examples: List[str]

    def to_dict(self) -> dict:
        return {
            "agent_share": None if self.agent_share is None else round(self.agent_share, 3),
            "submitted_lines": self.submitted_lines,
            "matched_lines": self.matched_lines,
            "agent_turns": self.agent_turns,
            "examples": self.examples,
        }


def _normalise(line: str) -> str:
    """Collapse the differences that are not provenance.

    Comments and indentation go, internal whitespace collapses. Variable
    names deliberately do NOT: renaming is a real edit, and treating it as
    cosmetic would let the measure claim more certainty than it has.
    """
    without_comment = _COMMENT.sub("", line)
    return _WS.sub(" ", without_comment).strip()


def _significant(code: str) -> List[str]:
    out = []
    for raw in (code or "").splitlines():
        line = _normalise(raw)
        if len(line) >= MIN_SIGNIFICANT_CHARS:
            out.append(line)
    return out


def _extract_code_blocks(text: str) -> List[str]:
    """Fenced blocks from an assistant reply, or the whole thing if unfenced."""
    blocks = re.findall(r"```[^\n`]*\n(.*?)```", text or "", re.DOTALL)
    return blocks if blocks else ([text] if text else [])


def attribute(submitted_code: str, agent_replies: Iterable[str]) -> Attribution:
    """Share of the submission that also appears in agent output."""
    replies = [r for r in agent_replies if r]
    submitted = _significant(submitted_code)

    if not submitted:
        # Nothing was submitted. Reporting 0% would read as "wrote it all
        # themselves", which is a claim about something that did not happen.
        return Attribution(None, 0, 0, len(replies), [])

    agent_lines = set()
    for reply in replies:
        for block in _extract_code_blocks(reply):
            agent_lines.update(_significant(block))

    if not agent_lines:
        return Attribution(0.0, len(submitted), 0, len(replies), [])

    matched = [line for line in submitted if line in agent_lines]
    return Attribution(
        agent_share=len(matched) / len(submitted),
        submitted_lines=len(submitted),
        matched_lines=len(matched),
        agent_turns=len(replies),
        # A handful is enough to show what kind of match this is; the full
        # list would be the file.
        examples=matched[:5],
    )
