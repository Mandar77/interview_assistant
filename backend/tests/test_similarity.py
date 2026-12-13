"""
Cross-submission similarity.
Location: backend/tests/test_similarity.py

Run: python tests/test_similarity.py

The measure has to survive two opposite failures, and the second is worse:

  * missing a copy whose variables were renamed -- the only evasion anybody
    actually attempts;
  * reporting two candidates who independently wrote the idiomatic answer.

The second is worse because it is an accusation, it is silent (nobody tells
you the match was spurious), and the reviewer has no way to check it except
by reading both submissions, which is the work the measure was supposed to
save. Most of what is asserted here is about not doing that.

The thresholds in similarity.py were set from the numbers these fixtures
produce, so the fixtures are the calibration and not just examples. If a
change moves them, the thresholds are what need rethinking.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402

logging.disable(logging.WARNING)

from services.proctoring_service import similarity as S  # noqa: E402

from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
#: Which test functions actually recorded a check. See suite_guard.
_ran: set = set()


def check(name, ok, detail=""):
    global _passed, _failed
    note_caller(_ran)
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name}" + (f" -- {detail}" if detail else ""))


# ---------------------------------------------------------------------------
# Fixtures: one problem, five genuinely different solutions, one copy.
# ---------------------------------------------------------------------------

STARTER = """class LRUCache:
    def __init__(self, capacity):
        pass

    def get(self, key):
        pass

    def put(self, key, value):
        pass
"""

LIST_BASED = """class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.store = {}
        self.order = []

    def get(self, key):
        if key not in self.store:
            return -1
        self.order.remove(key)
        self.order.append(key)
        return self.store[key]

    def put(self, key, value):
        if key in self.store:
            self.order.remove(key)
        elif len(self.store) >= self.capacity:
            oldest = self.order.pop(0)
            del self.store[oldest]
        self.store[key] = value
        self.order.append(key)
"""

#: LIST_BASED with every identifier renamed and comments added. The only
#: evasion that gets attempted, and the one tokenising exists to defeat.
COPY_RENAMED = """class LRUCache:
    def __init__(self, capacity):
        # how many entries we keep
        self.limit = capacity
        self.data = {}
        self.recent = []

    def get(self, key):
        if key not in self.data:
            return -1
        self.recent.remove(key)   # bump to most recent
        self.recent.append(key)
        return self.data[key]

    def put(self, key, value):
        if key in self.data:
            self.recent.remove(key)
        elif len(self.data) >= self.limit:
            evict = self.recent.pop(0)
            del self.data[evict]
        self.data[key] = value
        self.recent.append(key)
"""

ORDERED_DICT = """from collections import OrderedDict


class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.cache = OrderedDict()

    def get(self, key):
        if key not in self.cache:
            return -1
        self.cache.move_to_end(key)
        return self.cache[key]

    def put(self, key, value):
        if key in self.cache:
            self.cache.move_to_end(key)
        self.cache[key] = value
        if len(self.cache) > self.capacity:
            self.cache.popitem(last=False)
"""

DOUBLY_LINKED = """class Node:
    def __init__(self, k, v):
        self.k = k
        self.v = v
        self.prev = None
        self.next = None


class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.index = {}
        self.head = Node(0, 0)
        self.tail = Node(0, 0)
        self.head.next = self.tail
        self.tail.prev = self.head

    def _unlink(self, node):
        node.prev.next = node.next
        node.next.prev = node.prev

    def _push(self, node):
        node.next = self.head.next
        node.prev = self.head
        self.head.next.prev = node
        self.head.next = node

    def get(self, key):
        if key not in self.index:
            return -1
        node = self.index[key]
        self._unlink(node)
        self._push(node)
        return node.v

    def put(self, key, value):
        if key in self.index:
            self._unlink(self.index[key])
        elif len(self.index) >= self.capacity:
            last = self.tail.prev
            self._unlink(last)
            del self.index[last.k]
        node = Node(key, value)
        self.index[key] = node
        self._push(node)
"""

DEQUE_BASED = """from collections import deque


class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.values = {}
        self.uses = deque()

    def get(self, key):
        if key not in self.values:
            return -1
        self.uses.remove(key)
        self.uses.appendleft(key)
        return self.values[key]

    def put(self, key, value):
        if key in self.values:
            self.uses.remove(key)
        elif len(self.values) >= self.capacity:
            dropped = self.uses.pop()
            self.values.pop(dropped)
        self.values[key] = value
        self.uses.appendleft(key)
"""

TIMESTAMPS = """class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.entries = {}
        self.stamps = {}
        self.clock = 0

    def get(self, key):
        if key not in self.entries:
            return -1
        self.clock += 1
        self.stamps[key] = self.clock
        return self.entries[key]

    def put(self, key, value):
        if key not in self.entries and len(self.entries) >= self.capacity:
            victim = min(self.stamps, key=self.stamps.get)
            del self.entries[victim]
            del self.stamps[victim]
        self.clock += 1
        self.entries[key] = value
        self.stamps[key] = self.clock
"""


#: Half-length answers, the regime where the measure is weakest: less code
#: means fewer distinctive k-grams means a coarser ratio. These two are
#: genuinely independent -- a deque and an OrderedDict -- and score 0.895
#: against each other when the cohort is too small to learn a baseline
#: from. They are why SMALL_COHORT_FLOOR exists.
SHORT_DEQUE = """from collections import deque


class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.values = {}
        self.uses = deque()

    def get(self, key):
        if key not in self.values:
            return -1
        self.uses.remove(key)
        self.uses.appendleft(key)
        return self.values[key]
"""

SHORT_ORDERED = """from collections import OrderedDict


class LRUCache:
    def __init__(self, capacity):
        self.capacity = capacity
        self.cache = OrderedDict()

    def get(self, key):
        if key not in self.cache:
            return -1
        self.cache.move_to_end(key)
        return self.cache[key]
"""


INDEPENDENT = [
    ("list_based", LIST_BASED),
    ("ordered_dict", ORDERED_DICT),
    ("linked", DOUBLY_LINKED),
    ("deque", DEQUE_BASED),
    ("timestamps", TIMESTAMPS),
]


def sub(name, code, *, ai=False, question="q1", language="python"):
    return S.Submission(
        attempt_id=name,
        question_id=question,
        code=code,
        language=language,
        assistant_available=ai,
    )


def pairs(result):
    """Unordered pairs, so the two directions count once."""
    out = {}
    for m in result.matches:
        out[frozenset((m.attempt_id, m.other_attempt_id))] = m
    return out


def cohort(subs, starter=STARTER):
    return S.compare_cohort(subs, {"q1": starter} if starter else None)


# ---------------------------------------------------------------------------


def test_independent_solutions_are_not_accused():
    print("\nFive people who did not collude")
    result = cohort([sub(n, c) for n, c in INDEPENDENT])

    check("every pair was compared", result.compared == 10, str(result.compared))
    check("nothing was skipped", result.skipped == 0, str(result.skipped))
    # The assertion this module exists to make. Five different algorithms
    # for the same problem, sharing a class skeleton and method signatures.
    check("and nothing is reported", result.matches == [], str(pairs(result)))


def test_renaming_everything_does_not_hide_a_copy():
    print("\nThe only evasion anyone attempts")
    result = cohort([sub(n, c) for n, c in INDEPENDENT] + [sub("copy", COPY_RENAMED)])

    found = pairs(result)
    check("exactly one pair is reported", len(found) == 1, str(found))
    match = found.get(frozenset(("list_based", "copy")))
    check("and it is the right pair", match is not None, str(list(found)))
    if match:
        check("renaming every identifier hid nothing",
              match.similarity >= 0.95, str(match.similarity))
        check("it is flagged notable", match.to_dict()["notable"] is True, str(match.to_dict()))
        check("and marked structural, because both parsed",
              match.structural is True, str(match.structural))


def test_both_sides_of_a_pair_are_findable():
    print("\nEither candidate can be the one you opened")
    result = cohort([sub(n, c) for n, c in INDEPENDENT] + [sub("copy", COPY_RENAMED)])

    # A reviewer opens one attempt. "Who does this match" has to be
    # answerable from whichever of the two they happened to click.
    check("the match is recorded against list_based",
          result.max_for("list_based") is not None)
    check("and against copy", result.max_for("copy") is not None)
    check("an uninvolved attempt has no match",
          result.max_for("ordered_dict") is None,
          str(result.max_for("ordered_dict")))


def test_the_assistant_explains_convergence():
    print("\nTwo candidates, one model")
    subs = [sub(n, c) for n, c in INDEPENDENT]
    subs[0] = sub("list_based", LIST_BASED, ai=True)
    result = cohort(subs + [sub("copy", COPY_RENAMED, ai=True)])

    match = pairs(result).get(frozenset(("list_based", "copy")))
    check("the pair is still reported", match is not None)
    if match:
        # It must still be visible -- hiding it would hide real collusion on
        # an AI-permitted assessment. But an agent gives the same answer to
        # the same question, so this is the expected outcome and not a
        # finding, and the panel must not dress it as one.
        check("but marked as explained by the assistant",
              match.assistant_explains is True, str(match.assistant_explains))
        check("and therefore not notable",
              match.to_dict()["notable"] is False, str(match.to_dict()))


def test_one_side_using_the_assistant_explains_nothing():
    print("\nOnly one of them had it")
    subs = [sub(n, c) for n, c in INDEPENDENT]
    subs[0] = sub("list_based", LIST_BASED, ai=True)
    result = cohort(subs + [sub("copy", COPY_RENAMED, ai=False)])

    match = pairs(result).get(frozenset(("list_based", "copy")))
    # Convergence on the model requires both of them to have asked it.
    check("the excuse does not apply",
          match is not None and match.assistant_explains is False,
          str(match and match.assistant_explains))
    check("so it stays notable",
          match is not None and match.to_dict()["notable"] is True)


def test_a_pair_on_its_own_is_not_erased():
    print("\nTwo submissions, nothing to average against")
    # With a cohort of two, "a hash most of the cohort shares" is a hash
    # these two share -- which is the finding. The baseline filter has a
    # floor for exactly this.
    copied = cohort([sub("a", LIST_BASED), sub("b", COPY_RENAMED)])
    check("a copy between two people is still found",
          len(pairs(copied)) == 1, str(pairs(copied)))

    clean = cohort([sub("a", LIST_BASED), sub("b", DOUBLY_LINKED)])
    check("and two independent ones are still not",
          clean.matches == [], str(pairs(clean)))


def test_starter_code_is_not_evidence():
    print("\nThe employer's skeleton")
    long_starter = STARTER + "\n" + "\n".join(
        f"    def helper_{i}(self, a, b):\n        return a + b\n" for i in range(6)
    )
    everyone = [
        sub(n, long_starter + "\n" + c) for n, c in INDEPENDENT
    ]

    with_starter = S.compare_cohort(everyone, {"q1": long_starter})
    # The case that moved the threshold. Six extra scaffold methods leave
    # so little distinctive fingerprint that two merely-similar solutions
    # reached exactly 0.500 -- which is why the floor is 0.65 and not 0.5.
    check("a long starter does not make everyone a match",
          with_starter.matches == [], str(pairs(with_starter)))

    still_caught = S.compare_cohort(
        everyone + [sub("copy", long_starter + chr(10) + COPY_RENAMED)],
        {"q1": long_starter},
    )
    found_copy = pairs(still_caught)
    check("and the real copy survives the same starter",
          frozenset(("list_based", "copy")) in found_copy, str(found_copy))

    # And the measure still works when the employer supplied none, because
    # the common-hash baseline catches what subtraction cannot.
    none_given = S.compare_cohort(
        [sub(n, c) for n, c in INDEPENDENT] + [sub("copy", COPY_RENAMED)], None
    )
    found = pairs(none_given)
    check("with no starter supplied the copy is still the only pair",
          len(found) == 1 and frozenset(("list_based", "copy")) in found, str(found))


def test_a_dominating_starter_is_subtracted_even_in_a_pair():
    print("\nWhen the employer wrote most of the file")
    # The common-hash baseline is off below five submissions, so with a
    # cohort of two the explicit subtraction is the only thing standing
    # between a big starter and a false accusation. Measured on this
    # fixture: 0.75 without it, 0.0 with it.
    big_starter = "".join(
        f"def helper_{i}(values, index):\n"
        f"    total_{i} = {i}\n"
        f"    for item_{i} in values:\n"
        f"        total_{i} = total_{i} + item_{i} * index + {i}\n"
        f"    return total_{i}\n\n\n"
        for i in range(8)
    ) + "def solve(nums, target):\n    # Your code here\n    pass\n"

    hole = "    # Your code here\n    pass"
    one = big_starter.replace(hole, (
        "    seen = {}\n"
        "    for i, v in enumerate(nums):\n"
        "        if target - v in seen:\n"
        "            return [seen[target - v], i]\n"
        "        seen[v] = i\n"
        "    return []"
    ))
    two = big_starter.replace(hole, (
        "    for a in range(len(nums)):\n"
        "        for b in range(a + 1, len(nums)):\n"
        "            if nums[a] + nums[b] == target:\n"
        "                return [a, b]\n"
        "    return []"
    ))

    both = [sub("one", one), sub("two", two)]
    subtracted = S.compare_cohort(both, {"q1": big_starter})
    check("two different solutions are not a match",
          subtracted.matches == [], str(pairs(subtracted)))

    # How much the subtraction is worth, measured where it is visible
    # rather than through the floor. Both numbers are below REPORT_FLOOR,
    # so neither would be reported -- but one is half the other, and the
    # margin is what keeps a longer starter or a noisier problem from
    # crossing it.
    #
    # Worth knowing why it is not worse: a starter of twenty identical
    # helper methods does NOT push this towards 1.0, because tokenising
    # collapses their identifiers and all twenty fingerprint as one. The
    # tokeniser limits how much damage a repetitive starter can do before
    # the subtraction gets a chance.
    one_fp = S.print_submission(one, "python").parsed
    two_fp = S.print_submission(two, "python").parsed
    starter_fp = S.print_submission(big_starter, "python").parsed
    raw = S.containment(one_fp, two_fp)
    clean = S.containment(
        S.without(one_fp, starter_fp), S.without(two_fp, starter_fp)
    )
    check("leaving the starter in roughly doubles the noise",
          raw is not None and raw > 0.4, str(raw))
    check("and subtracting it removes essentially all of that",
          clean is not None and clean < 0.05, str(clean))

    # And a genuine copy under the same dominating starter still lands.
    copied = S.compare_cohort(
        [sub("one", one), sub("clone", one.replace("seen", "cache").replace("v", "val"))],
        {"q1": big_starter},
    )
    check("while a real copy under the same starter is still found",
          len(pairs(copied)) == 1, str(pairs(copied)))


def test_the_fingerprint_is_actually_a_compression():
    print("\nThe window has to discard most of the k-grams")
    # Without this the fingerprint is the whole k-gram list, every pair
    # comparison gets slower by the same factor, and MAX_COHORT is wrong.
    # The paper's expected density is 2/(w+1); this asserts the far weaker
    # property that it is at least halving, which is what the cohort cost
    # model depends on.
    for name, code in INDEPENDENT:
        tokens, _ = S.tokenise(code, "python")
        kgrams = S._kgram_hashes(tokens)
        kept = S._winnow(kgrams)
        check(f"{name}: fingerprint is under half the k-grams",
              len(kept) <= len(kgrams) / 2, f"{len(kept)} of {len(kgrams)}")

    # Consistent selection is the property that makes matching work at all:
    # the same token run must choose the same hash in both documents.
    run = "    total = a * b + c - d / e + f * g - h + a * b - c\n"
    left = S.fingerprint("def left(a, b, c, d, e, f, g, h):\n" + run, "python")
    right = S.fingerprint("def right(a, b, c, d, e, f, g, h):\n" + run, "python")
    check("the same run of tokens selects the same hashes in both files",
          len(left.hashes & right.hashes) > 0,
          f"{len(left.hashes)} / {len(right.hashes)}")


def test_a_small_cohort_admits_what_it_cannot_see():
    print("\nToo few submissions to know what is idiomatic")
    # The measurement behind SMALL_COHORT_FLOOR: with no baseline, the
    # worst independent pair scores 0.895 and the weakest true copy 0.909.
    # Nothing separates those, so below MIN_COHORT_FOR_BASELINE only
    # near-identity is reported -- and the result says the rule applied,
    # because "nothing found" means less when only near-identity could
    # have been found.
    half_copy = LIST_BASED.split("    def put")[0] + (
        "    def put(self, key, value):\n        raise NotImplementedError\n"
    )

    small = S.compare_cohort([sub("a", LIST_BASED), sub("b", half_copy)], None)
    check("the small-cohort rule is recorded",
          small.baseline_applied is False, str(small.to_dict()))
    check("and it travels in the dict",
          small.to_dict()["baseline_applied"] is False, str(small.to_dict()))

    # The pair the rule exists for: two independent half-length answers,
    # both keeping a dict plus an ordering structure. Their raw containment
    # clears the ordinary floor comfortably -- so without the small-cohort
    # rule this would be reported, and it would be an accusation against
    # two people who wrote different programs.
    left = S.print_submission(SHORT_DEQUE, "python").parsed
    right = S.print_submission(SHORT_ORDERED, "python").parsed
    raw = S.containment(left, right)
    check("two independent short answers clear the ordinary floor",
          raw is not None and raw > S.REPORT_FLOOR, str(raw))
    check("but fall below the one a baseline-less cohort uses",
          raw is not None and raw < S.SMALL_COHORT_FLOOR, str(raw))

    noisy = S.compare_cohort(
        [sub("deque", SHORT_DEQUE), sub("ordered", SHORT_ORDERED)], None
    )
    check("so they are not reported",
          noisy.matches == [], str(pairs(noisy)))

    # A near-identical pair still lands, because that is above the rule's
    # floor and nothing else explains it.
    obvious = S.compare_cohort([sub("a", LIST_BASED), sub("b", COPY_RENAMED)], None)
    check("but a renamed copy still lands",
          len(pairs(obvious)) == 1, str(pairs(obvious)))

    # Add enough submissions to learn a baseline from and the same partial
    # copy becomes reportable. The cohort size is what changed, not the code.
    big = S.compare_cohort(
        [sub(n, c) for n, c in INDEPENDENT] + [sub("half", half_copy)], None
    )
    check("with a real cohort the baseline is applied",
          big.baseline_applied is True, str(big.to_dict()))
    check("and the same partial copy is found",
          frozenset(("list_based", "half")) in pairs(big), str(pairs(big)))


def test_questions_are_compared_separately():
    print("\nOne question at a time")
    result = S.compare_cohort(
        [
            sub("a", LIST_BASED, question="q1"),
            sub("b", COPY_RENAMED, question="q2"),
        ],
        None,
    )
    # Two answers to two different problems have nothing to say about each
    # other, however alike they look.
    check("submissions to different questions are never compared",
          result.compared == 0, str(result.compared))
    check("and nothing is reported", result.matches == [])


def test_nothing_to_compare_reports_nothing():
    print("\nStubs and empty submissions")
    result = S.compare_cohort(
        [sub("a", "pass\n"), sub("b", "pass\n"), sub("c", LIST_BASED)], None
    )
    check("short submissions are skipped, not scored",
          result.skipped == 2, str(result.skipped))
    check("and nothing is reported about them", result.matches == [])

    empty = S.fingerprint("", "python")
    check("an empty submission is not comparable", empty.comparable is False)
    check("containment against it is None, not 0.0",
          S.containment(empty, S.fingerprint(LIST_BASED, "python")) is None)


def test_code_that_does_not_parse_still_compares():
    print("\nRan out of time mid-line")
    broken = LIST_BASED.rsplit("\n", 3)[0] + "\n        self.order.append(ke"
    result = S.compare_cohort([sub("whole", LIST_BASED), sub("broken", broken)], None)

    match = pairs(result).get(frozenset(("whole", "broken")))
    # Both sides fall back to the generic scanner, because comparing a
    # parsed token stream against a scanned one compares two different
    # vocabularies and reports a true match as nothing.
    check("a truncated copy is still caught", match is not None, str(pairs(result)))
    if match:
        check("and is reported as non-structural",
              match.structural is False, str(match.structural))


def test_it_works_on_a_language_with_no_parser():
    print("\nJavaScript, no grammar available")
    js = """function twoSum(nums, target) {
  const seen = new Map();
  for (let i = 0; i < nums.length; i++) {
    const need = target - nums[i];
    if (seen.has(need)) return [seen.get(need), i];
    seen.set(nums[i], i);
  }
  return [];
}"""
    js_renamed = """function twoSum(arr, goal) {
  // lookup table
  const cache = new Map();
  for (let idx = 0; idx < arr.length; idx++) {
    const want = goal - arr[idx];
    if (cache.has(want)) return [cache.get(want), idx];
    cache.set(arr[idx], idx);
  }
  return [];
}"""
    js_independent = """function twoSum(nums, target) {
  for (let a = 0; a < nums.length; a++) {
    for (let b = a + 1; b < nums.length; b++) {
      if (nums[a] + nums[b] === target) {
        return [a, b];
      }
    }
  }
  return [];
}"""
    result = S.compare_cohort(
        [
            sub("js", js, language="javascript"),
            sub("js_renamed", js_renamed, language="javascript"),
            sub("js_indep", js_independent, language="javascript"),
        ],
        None,
    )
    found = pairs(result)
    check("the renamed copy is caught without a grammar",
          frozenset(("js", "js_renamed")) in found, str(found))
    check("and the independent one is not",
          frozenset(("js", "js_indep")) not in found, str(found))


def test_the_hash_survives_a_restart():
    print("\nFingerprints have to mean the same thing tomorrow")
    # Python randomises str hashing per process. A fingerprint built with
    # the builtin hash would stop matching after a restart, and the symptom
    # would be "detection quietly got worse", not a traceback.
    script = (
        "import sys; sys.path.insert(0, %r);"
        "from services.proctoring_service.similarity import fingerprint;"
        "print(sorted(fingerprint('def f(a, b):\\n    return a + b + a + b + a\\n',"
        " 'python').hashes))" % os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    runs = set()
    for seed in ("0", "1", "random"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        out = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, env=env
        )
        runs.add(out.stdout.strip())
    check("the same code fingerprints identically under every hash seed",
          len(runs) == 1, str(runs)[:200])


def test_hostile_input_finishes():
    print("\n50 KB of the worst thing a candidate can type")
    # Candidate code is attacker-controlled and the literal stripper is the
    # part that would be a regex in most implementations. These are the
    # inputs that make the obvious regex quadratic.
    for label, payload in (
        ("an unterminated string", '"' + "a" * 50_000),
        ("nothing but comment characters", "#" * 50_000),
        ("deeply nested parens", "(" * 25_000 + ")" * 25_000),
        ("one enormous token", "x" * 50_000),
    ):
        start = time.perf_counter()
        S.print_submission(payload, "python")
        elapsed = time.perf_counter() - start
        check(f"{label} finishes fast", elapsed < 2.0, f"{elapsed:.2f}s")


def test_a_large_cohort_is_truncated_out_loud():
    print("\nMore submissions than can be compared")
    many = [sub(f"a{i}", LIST_BASED + f"\n# {i}\n") for i in range(S.MAX_COHORT + 5)]
    result = S.compare_cohort(many, None)
    check("the cohort is capped", result.truncated is True)
    # Silently comparing a subset and reporting it as the whole cohort
    # would be a clean-looking result built on a slice nobody chose.
    check("and says so", result.to_dict()["truncated"] is True)

    small = S.compare_cohort([sub("a", LIST_BASED), sub("b", ORDERED_DICT)], None)
    check("a normal cohort is not", small.truncated is False)


def test_winnowing_catches_any_long_enough_shared_run():
    print("\nThe guarantee the algorithm actually makes")
    # Winnowing promises to detect any shared substring of KGRAM + WINDOW - 1
    # tokens. Build two otherwise-unrelated files sharing exactly that much.
    shared = "    total = a * b + c - d / e + f * g - h\n"
    left = "def left(a, b, c, d, e, f, g, h):\n" + shared + "    return total\n"
    right = "def right(a, b, c, d, e, f, g, h):\n" + shared + "    return -total\n"

    lf = S.fingerprint(left, "python")
    rf = S.fingerprint(right, "python")
    check("a shared run of k+w-1 tokens produces a shared hash",
          len(lf.hashes & rf.hashes) > 0,
          f"{len(lf.hashes)} vs {len(rf.hashes)}")


def main():
    print("=" * 70)
    print("CROSS-SUBMISSION SIMILARITY")
    print("=" * 70)
    test_independent_solutions_are_not_accused()
    test_renaming_everything_does_not_hide_a_copy()
    test_both_sides_of_a_pair_are_findable()
    test_the_assistant_explains_convergence()
    test_one_side_using_the_assistant_explains_nothing()
    test_a_pair_on_its_own_is_not_erased()
    test_starter_code_is_not_evidence()
    test_a_dominating_starter_is_subtracted_even_in_a_pair()
    test_the_fingerprint_is_actually_a_compression()
    test_a_small_cohort_admits_what_it_cannot_see()
    test_questions_are_compared_separately()
    test_nothing_to_compare_reports_nothing()
    test_code_that_does_not_parse_still_compares()
    test_it_works_on_a_language_with_no_parser()
    test_the_hash_survives_a_restart()
    test_hostile_input_finishes()
    test_a_large_cohort_is_truncated_out_loud()
    test_winnowing_catches_any_long_enough_shared_run()

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())
