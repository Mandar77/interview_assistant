"""
How alike two candidates' submissions are.
Location: backend/services/proctoring_service/similarity.py

The one integrity signal this platform was bluffing. Everything else it
reports is observed -- a tab lost focus, a paste was blocked, a second face
appeared -- but "did two people submit the same code" was never computed,
so two candidates handing in byte-identical solutions looked as clean as
two who had never met.

This is winnowing (Schleimer, Wilkerson & Aiken, 2003), the algorithm behind
MOSS and Dolos. Tokenise, hash overlapping k-grams, keep the minimum hash in
each sliding window. Two documents sharing any run of `KGRAM + WINDOW - 1`
tokens are guaranteed to share a fingerprint, and the fingerprint is a small
set of integers, which is what makes an all-pairs comparison affordable on a
free-tier container.

Pure stdlib on purpose. Dolos is a Node package with tree-sitter grammars;
this has to run next to the request handler inside 512 MB.

Three things it must not be read as
-----------------------------------
**Starter code is not evidence.** Every submission to a question contains
the starter the employer wrote. Left in, it puts a floor under every pair
and the floor rises the longer the starter is. It is fingerprinted
separately and subtracted. Nothing else about this measure matters as much.

**Convergent solutions are not evidence.** There are not many ways to write
two-sum with a dict, and the short, boilerplate-heavy answers typical of a
screening question converge hardest. The thresholds below are set high for
exactly this reason, and a 50% match between two independent twenty-line
answers is unremarkable.

**And the one specific to this product: the assistant explains it.** Two
candidates who both asked an agent for the same problem will get back
near-identical code, having never communicated. On an assessment that
permits the assistant, a high similarity is the expected outcome, not a
finding -- so `compare_cohort` marks every pair where the assistant could
account for it, and `suspicion.py` declines to score those. Reporting
agent-convergence as suspected collusion would punish candidates for using
a tool the assessment told them to use, which is a worse failure than
missing a real match.

**And a failure mode worth stating, because it is structural.** Hashes
common to most of the cohort are subtracted as boilerplate (see
`COMMON_SHARE`). If an entire cohort worked from the same leaked solution,
that solution IS the boilerplate, and this reports nothing. Measured: 300
near-identical submissions produce zero pairs. Every baseline-subtracting
detector has this property, MOSS included, and it is the right trade --
the alternative is accusing everybody in a cohort who wrote the idiomatic
answer. But it means a silent result is not an all-clear.

So: a pointer at a pair of submissions for a human to open side by side.
Never a verdict, and deliberately not a number that can stand alone.
"""

from __future__ import annotations

import hashlib
import io
import keyword
import re
import tokenize
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

#: Tokens per k-gram. Dolos defaults to 23 and MOSS to similar, both tuned
#: for whole programming assignments of several hundred lines. A screening
#: answer is ten to thirty lines -- maybe 120 tokens -- and k=23 leaves so
#: few k-grams that one shared line swings the score. Smaller k is noisier
#: per k-gram and far more stable on short inputs, which is the trade that
#: matters here.
KGRAM = 9

#: Sliding window over the k-gram hashes. Guarantees detection of any shared
#: run of KGRAM + WINDOW - 1 = 12 tokens.
WINDOW = 4

#: Below this many tokens after normalisation there is nothing to compare:
#: a stub, an empty submission, or `pass`. Those report None, not 0.0 --
#: zero would claim two submissions were found to be different.
MIN_TOKENS = 30

#: Containment below this is not reported.
#:
#: Set from measurement, not taste. Across every fixture in
#: test_similarity.py -- five genuinely different LRU implementations, with
#: no starter, a normal starter and a deliberately bloated one:
#:
#:     independent pairs          0.077 - 0.500
#:     a half-finished copy       0.800
#:     a copy truncated mid-line  0.889
#:     a copy with every
#:       identifier renamed       1.000
#:     a verbatim copy            1.000
#:
#: The gap between 0.500 and 0.800 is where this sits, with room on both
#: sides. The worst independent pair is two solutions that both keep a dict
#: plus an ordering structure and differ only in which one -- genuinely
#: similar code, honestly scored.
REPORT_FLOOR = 0.65

#: Worth a reviewer's time on its own. At the weakest true copy measured,
#: so a candidate who copied and then ran out of time still clears it.
NOTABLE = 0.8

#: Hashes appearing in more than this share of a question's submissions are
#: dropped before any pair is compared.
#:
#: This is the fix for the problem that nearly sank the measure. Subtracting
#: the starter's fingerprint removes k-grams IDENTICAL to the starter, but
#: not k-grams that straddle the boundary between the employer's skeleton
#: and the candidate's body -- and a class skeleton generates a lot of
#: those. Measured: two genuinely different LRU-cache implementations, one
#: using a list and one using OrderedDict, scored 0.658 against each other
#: purely on the shared method signatures. That is a false accusation.
#:
#: A k-gram that shows up in most of the cohort is not distinctive by
#: definition, whoever wrote it. Dropping those removes the skeleton, the
#: starter, the idiomatic line everyone writes, and the language's own
#: boilerplate, without needing to know which is which.
COMMON_SHARE = 0.5

#: Below this many submissions the common-hash filter is not applied. With
#: three submissions, "appears in more than half" means "appears in two",
#: which is precisely the pair a reviewer wants to see.
MIN_COHORT_FOR_BASELINE = 5

#: The floor that applies when the cohort was too small for a baseline.
#:
#: This is not a tuned number, it is an admission. Measured on short
#: submissions with no baseline available, every pair of every pair:
#:
#:     worst INDEPENDENT pair   0.895
#:     weakest TRUE copy        0.909
#:
#: Fourteen thousandths apart. There is no threshold in that gap, because
#: the baseline is the thing that made containment mean anything and with
#: four submissions there is no sample to learn "the idiomatic answer"
#: from. So below MIN_COHORT_FOR_BASELINE only near-identity is reported.
#:
#: What that costs: a partial copy between two candidates goes unreported
#: on a small assessment. What it buys: two people who both wrote the
#: obvious answer are not accused of collusion. The second is the error
#: worth avoiding -- it is an accusation, it is silent, and the reviewer
#: has no way to check it except by doing the work the measure was
#: supposed to save.
SMALL_COHORT_FLOOR = 0.95

#: All-pairs is quadratic. Fifty submissions is 1,225 set intersections of
#: ~100 integers, which is microseconds; five thousand is 12.5 million and
#: a request timeout on a 0.1-CPU instance. Past this the cohort is
#: truncated and `truncated` is set, so the panel can say so rather than
#: quietly comparing a subset.
MAX_COHORT = 300

#: Language keywords kept verbatim by the fallback tokeniser. Identifiers
#: are collapsed to `N`, so without this a keyword would be indistinguishable
#: from a variable name and `return x` would match `foo bar`.
_FALLBACK_KEYWORDS = frozenset(
    """
    if else elif for while do switch case default break continue return
    function func def fn class struct interface enum new delete this self
    var let const static public private protected void int long float double
    bool boolean char string str list dict map set array try catch except
    finally throw throws raise import from include package namespace using
    export extends implements async await yield lambda in of is not and or
    true false null nil none undefined
    """.split()
)

#: k-gram separator. chr(0) rather than a backslash escape: a token can
#: be any operator, and a separator that could itself appear in one would
#: make "a b" and "a" + sep + "b" hash alike.
_SEP = chr(0)

_WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_NUMBER = re.compile(r"[0-9]+")


@dataclass(frozen=True)
class Fingerprint:
    """A submission reduced to a set of selected k-gram hashes."""

    hashes: frozenset
    token_count: int
    #: False when the tokeniser could not parse it as the stated language and
    #: fell back to the generic scanner. Carried so a reviewer is not told a
    #: structural match was found when the structure was guessed.
    parsed: bool

    @property
    def comparable(self) -> bool:
        return self.token_count >= MIN_TOKENS and bool(self.hashes)


@dataclass
class Match:
    """One pair, and why it may be innocent."""

    attempt_id: str
    other_attempt_id: str
    question_id: Optional[str]
    #: Share of the smaller fingerprint present in both, 0.0-1.0.
    similarity: float
    shared_hashes: int
    #: True when BOTH attempts had the assistant available. The agent gives
    #: the same answer to the same question, so this pair has an explanation
    #: that has nothing to do with the two candidates.
    assistant_explains: bool
    #: False when either side had to be tokenised by the fallback scanner.
    structural: bool

    def to_dict(self) -> dict:
        return {
            "attempt_id": self.attempt_id,
            "other_attempt_id": self.other_attempt_id,
            "question_id": self.question_id,
            "similarity": round(self.similarity, 3),
            "shared_hashes": self.shared_hashes,
            "assistant_explains": self.assistant_explains,
            "structural": self.structural,
            "notable": self.similarity >= NOTABLE and not self.assistant_explains,
        }


@dataclass
class CohortResult:
    """Every reportable pair in one assessment, plus what was left out."""

    matches: List[Match] = field(default_factory=list)
    compared: int = 0
    #: Submissions skipped for being too short to say anything about.
    skipped: int = 0
    truncated: bool = False
    #: False when the cohort was too small to learn what its submissions
    #: have in common, so only near-identical pairs were reportable. The
    #: panel has to say this: "nothing found" means something different
    #: when only near-identity could have been found.
    baseline_applied: bool = True

    def to_dict(self) -> dict:
        return {
            "matches": [m.to_dict() for m in self.matches],
            "compared": self.compared,
            "skipped": self.skipped,
            "truncated": self.truncated,
            "baseline_applied": self.baseline_applied,
        }

    def max_for(self, attempt_id: str) -> Optional[Match]:
        """That attempt's strongest reportable match, if it has one."""
        mine = [m for m in self.matches if m.attempt_id == attempt_id]
        return max(mine, key=lambda m: m.similarity) if mine else None


# ---------------------------------------------------------------------------
# Tokenising
# ---------------------------------------------------------------------------


def _strip_literals(code: str) -> str:
    """Replace string literals and comments with single markers.

    A hand-written scan rather than a regex. The obvious pattern for a
    string literal -- `"(?:[^"\\\\]|\\\\.)*"` -- is an alternation inside a
    star, which backtracks quadratically on an unterminated quote, and
    candidate code is attacker-controlled input up to 50 KB. This is one
    pass over the characters and cannot do anything but finish.
    """
    out: List[str] = []
    i, n = 0, len(code)
    while i < n:
        ch = code[i]
        if ch in "\"'":
            quote = ch
            # Triple quotes are a docstring or a block comment; either way
            # the content is not provenance.
            triple = code[i : i + 3] == quote * 3
            end = quote * 3 if triple else quote
            i += len(end)
            while i < n:
                if code[i] == "\\":
                    i += 2
                    continue
                if code[i : i + len(end)] == end:
                    i += len(end)
                    break
                if not triple and code[i] == "\n":
                    break  # unterminated: stop at end of line, as a parser would
                i += 1
            out.append(" S ")
        elif ch == "#" or code[i : i + 2] == "//":
            while i < n and code[i] != "\n":
                i += 1
        elif code[i : i + 2] == "/*":
            i += 2
            while i < n and code[i : i + 2] != "*/":
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _fallback_tokens(code: str) -> List[str]:
    """Language-agnostic token stream. Identifiers collapse to `N`.

    Collapsing identifiers is the whole point: renaming every variable is
    the first thing anyone does to a copied file, and it leaves the token
    structure untouched.
    """
    stripped = _strip_literals(code)
    tokens: List[str] = []
    i, n = 0, len(stripped)
    while i < n:
        ch = stripped[i]
        if ch.isspace():
            i += 1
            continue
        word = _WORD.match(stripped, i)
        if word:
            text = word.group()
            tokens.append(text if text.lower() in _FALLBACK_KEYWORDS else "N")
            i = word.end()
            continue
        num = _NUMBER.match(stripped, i)
        if num:
            tokens.append("#")
            i = num.end()
            continue
        tokens.append(ch)
        i += 1
    # ` S ` came back from _strip_literals as the identifier S; the fallback
    # keyword list does not contain it, so it is already an `N`. That is
    # correct -- a string literal and a variable are both opaque here.
    return tokens


def _python_tokens(code: str) -> Optional[List[str]]:
    """Real Python tokens, or None if it does not parse.

    Submissions frequently do not parse -- the candidate ran out of time
    mid-line. That is not an error here, it is a fall-through to the generic
    scanner, which handles broken input by not caring about it.
    """
    skip = {
        tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
        tokenize.DEDENT, tokenize.ENDMARKER, tokenize.ENCODING,
    }
    out: List[str] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type in skip:
                continue
            if tok.type == tokenize.NAME:
                # Keywords carry structure; names do not. `seen` and `cache`
                # are the same token, which is what survives a rename.
                out.append(tok.string if keyword.iskeyword(tok.string) else "N")
            elif tok.type == tokenize.NUMBER:
                out.append("#")
            elif tok.type == tokenize.STRING:
                out.append("S")
            else:
                out.append(tok.string)
    except (tokenize.TokenError, IndentationError, SyntaxError, ValueError):
        return None
    return out


def tokenise(code: str, language: Optional[str] = None) -> Tuple[List[str], bool]:
    """Normalised tokens, and whether a real parser produced them."""
    if (language or "").lower().startswith("py"):
        tokens = _python_tokens(code or "")
        if tokens is not None:
            return tokens, True
    return _fallback_tokens(code or ""), False


# ---------------------------------------------------------------------------
# Winnowing
# ---------------------------------------------------------------------------


def _hash(kgram: Sequence[str]) -> int:
    """A 64-bit hash of one k-gram.

    NOT the builtin `hash`. Python randomises string hashing per process,
    so builtin hashes cannot be stored, cannot be compared across workers,
    and would silently stop matching after a restart -- a bug that would
    look like "collusion detection quietly got worse" rather than like a
    bug. blake2b is stdlib, deterministic, and 64 bits, which keeps
    accidental collisions negligible across a few tens of thousands of
    k-grams where a 32-bit CRC would not.
    """
    return int.from_bytes(
        hashlib.blake2b(_SEP.join(kgram).encode("utf-8"), digest_size=8).digest(),
        "big",
    )


def _kgram_hashes(tokens: Sequence[str]) -> List[int]:
    """Hash every overlapping run of KGRAM tokens."""
    if len(tokens) < KGRAM:
        return []
    return [_hash(tokens[i : i + KGRAM]) for i in range(len(tokens) - KGRAM + 1)]


def _winnow(hashes: Sequence[int]) -> frozenset:
    """Keep the minimum hash of each window, rightmost on a tie.

    Rightmost is the rule in the paper. It is worth saying what that does
    and does not buy, because the obvious claim is wrong: on every fixture
    in test_similarity.py, selecting the leftmost minimum instead produces
    a fingerprint of exactly the same size. It is not a compression trick.

    What the rule gives is consistent selection -- the same run of tokens
    picks the same hash wherever it appears, in any document -- which is
    what makes two copies of a passage fingerprint alike. The compression
    comes from the window itself: roughly a third of the k-grams survive
    here, against the paper's 2/(w+1) density bound.
    """
    if not hashes:
        return frozenset()
    if len(hashes) <= WINDOW:
        return frozenset([min(hashes)])

    selected = set()
    previous_index = -1
    for start in range(len(hashes) - WINDOW + 1):
        window = hashes[start : start + WINDOW]
        smallest = min(window)
        # rightmost occurrence of the minimum within this window
        offset = len(window) - 1 - window[::-1].index(smallest)
        index = start + offset
        if index != previous_index:
            selected.add(smallest)
            previous_index = index
    return frozenset(selected)


def fingerprint(code: str, language: Optional[str] = None) -> Fingerprint:
    """Reduce one submission to its selected k-gram hashes."""
    tokens, parsed = tokenise(code, language)
    return Fingerprint(
        hashes=_winnow(_kgram_hashes(tokens)),
        token_count=len(tokens),
        parsed=parsed,
    )


def without(base: Fingerprint, subtract: Optional[Fingerprint]) -> Fingerprint:
    """`base` minus everything the starter code already contained.

    Not an optimisation. Every submission to a question contains the
    employer's starter, so leaving it in means every pair matches at a floor
    set by how much starter the employer wrote -- and the employer who wrote
    the most scaffolding would see the most collusion.
    """
    if subtract is None or not subtract.hashes:
        return base
    return Fingerprint(
        hashes=base.hashes - subtract.hashes,
        # Token count is left alone: it measures whether the candidate wrote
        # enough to compare, and the starter is part of what they handed in.
        token_count=base.token_count,
        parsed=base.parsed,
    )


def containment(a: Fingerprint, b: Fingerprint) -> Optional[float]:
    """Share of the SMALLER fingerprint found in both.

    Containment rather than Jaccard. If one candidate submits the shared
    solution and the other submits it plus forty more lines of their own,
    Jaccard reads that as a weak match because the union grew. Containment
    reports it as what it is: one of these is entirely inside the other.
    """
    if not (a.comparable and b.comparable):
        return None
    smaller = min(len(a.hashes), len(b.hashes))
    if smaller == 0:
        return None
    return len(a.hashes & b.hashes) / smaller


# ---------------------------------------------------------------------------
# Cohorts
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SubmissionPrint:
    """Both tokenisations of one submission.

    Two fingerprints, not one, because a parsed token stream and a
    fallback-scanned one are different vocabularies and comparing across
    them is meaningless. Measured: the same solution, one copy truncated
    mid-line so it no longer parses, scored 0.389 parsed-against-fallback
    -- a true match reported as nothing. Compared like with like it is a
    real number.

    So every submission gets a fallback print always, and a parsed print
    when the language has a parser and the code survives it. A pair uses
    the parsed prints only when both sides have one.
    """

    parsed: Optional[Fingerprint]
    fallback: Fingerprint

    def shared_basis(self, other: "SubmissionPrint") -> Tuple[Fingerprint, Fingerprint, bool]:
        """The two fingerprints to compare, and whether they are structural."""
        if self.parsed is not None and other.parsed is not None:
            return self.parsed, other.parsed, True
        return self.fallback, other.fallback, False


def print_submission(code: str, language: Optional[str] = None) -> SubmissionPrint:
    """Fingerprint one submission both ways."""
    parsed_fp: Optional[Fingerprint] = None
    if (language or "").lower().startswith("py"):
        tokens = _python_tokens(code or "")
        if tokens is not None:
            parsed_fp = Fingerprint(
                hashes=_winnow(_kgram_hashes(tokens)),
                token_count=len(tokens),
                parsed=True,
            )
    fallback_tokens = _fallback_tokens(code or "")
    return SubmissionPrint(
        parsed=parsed_fp,
        fallback=Fingerprint(
            hashes=_winnow(_kgram_hashes(fallback_tokens)),
            token_count=len(fallback_tokens),
            parsed=False,
        ),
    )


def _drop(fp: Fingerprint, common: frozenset) -> Fingerprint:
    return Fingerprint(
        hashes=fp.hashes - common, token_count=fp.token_count, parsed=fp.parsed
    )


def _common_hashes(prints: Sequence[Fingerprint]) -> frozenset:
    """Hashes shared by more than COMMON_SHARE of the cohort."""
    if len(prints) < MIN_COHORT_FOR_BASELINE:
        return frozenset()
    counts: Dict[int, int] = {}
    for fp in prints:
        for h in fp.hashes:
            counts[h] = counts.get(h, 0) + 1
    limit = COMMON_SHARE * len(prints)
    return frozenset(h for h, n in counts.items() if n > limit)


@dataclass
class Submission:
    """One candidate's answer to one question, with the context that excuses it."""

    attempt_id: str
    question_id: Optional[str]
    code: str
    language: Optional[str] = None
    #: Whether this attempt's assessment permitted the assistant. Two
    #: attempts that both had it are expected to converge.
    assistant_available: bool = False


def compare_cohort(
    submissions: Iterable[Submission],
    starter_code: Optional[Dict[Optional[str], str]] = None,
) -> CohortResult:
    """Every reportable pair, within each question.

    Pairs are compared only within the same question_id. Comparing across
    questions would match two candidates' answers to two different problems,
    which says nothing except that both wrote Python.

    Two subtractions happen before anything is compared, and the measure is
    worthless without them:

    1. `starter_code` -- the skeleton the employer supplied, removed from
       every submission that contains it. Supply it.
    2. whatever most of the cohort has in common anyway, removed from all of
       them. This catches what (1) cannot: k-grams straddling the join
       between the employer's signature and the candidate's body, and the
       one idiomatic line everybody writes.
    """
    result = CohortResult()

    items = list(submissions)
    if len(items) > MAX_COHORT:
        items = items[:MAX_COHORT]
        result.truncated = True

    starters: Dict[Optional[str], SubmissionPrint] = {}
    for question_id, code in (starter_code or {}).items():
        starters[question_id] = print_submission(code, "python")

    by_question: Dict[Optional[str], List[Tuple[Submission, SubmissionPrint]]] = {}
    for sub in items:
        printed = print_submission(sub.code, sub.language)
        starter = starters.get(sub.question_id)
        if starter is not None:
            printed = SubmissionPrint(
                parsed=(
                    without(printed.parsed, starter.parsed)
                    if printed.parsed is not None
                    else None
                ),
                fallback=without(printed.fallback, starter.fallback),
            )
        # Comparability is judged on the fallback print, which every
        # submission has. A submission whose parsed form is too short is
        # too short either way.
        if not printed.fallback.comparable:
            result.skipped += 1
            continue
        by_question.setdefault(sub.question_id, []).append((sub, printed))

    for question_id, group in by_question.items():
        # Each basis gets its own baseline: the parsed and fallback streams
        # are different vocabularies, so a hash common to one says nothing
        # about the other.
        common_parsed = _common_hashes(
            [pr.parsed for _, pr in group if pr.parsed is not None]
        )
        common_fallback = _common_hashes([pr.fallback for _, pr in group])

        # Too few submissions to know what they have in common. Containment
        # over what is left is noise at anything but near-identity -- see
        # SMALL_COHORT_FLOOR for the measurements.
        has_baseline = len(group) >= MIN_COHORT_FOR_BASELINE
        floor = REPORT_FLOOR if has_baseline else SMALL_COHORT_FLOOR
        if not has_baseline:
            result.baseline_applied = False

        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                left, left_print = group[i]
                right, right_print = group[j]
                result.compared += 1

                left_fp, right_fp, structural = left_print.shared_basis(right_print)
                common = common_parsed if structural else common_fallback
                left_fp = _drop(left_fp, common)
                right_fp = _drop(right_fp, common)

                score = containment(left_fp, right_fp)
                if score is None or score < floor:
                    continue

                shared = len(left_fp.hashes & right_fp.hashes)
                explained = bool(
                    left.assistant_available and right.assistant_available
                )
                # Recorded from both sides. A reviewer opens one candidate,
                # and "who does this match" has to be answerable from
                # whichever of the two they happened to open.
                for a, b in ((left, right), (right, left)):
                    result.matches.append(
                        Match(
                            attempt_id=a.attempt_id,
                            other_attempt_id=b.attempt_id,
                            question_id=question_id,
                            similarity=score,
                            shared_hashes=shared,
                            assistant_explains=explained,
                            structural=structural,
                        )
                    )

    result.matches.sort(key=lambda m: m.similarity, reverse=True)
    return result
