"""
Repository contract tests.
Location: backend/tests/test_sql_repository.py

Run: python tests/test_sql_repository.py

`SqlRepository` exists to stop silent data loss on Render's ephemeral disk. It
can only do that if it behaves exactly like `JsonRepository`, because every
service is written against `Repository` and has no idea which one it has. A
difference in behaviour between them is not a cosmetic bug -- it is the kind
that appears only in production, on the backend nobody runs locally.

So the assertions below are written once and run against **both**
implementations. JsonRepository runs for real against a temporary directory.
SqlRepository runs against an in-memory PostgREST built on httpx's
MockTransport: it parses the same query strings the real service parses, so it
exercises the filter and ordering construction rather than mocking it away.

What this does not prove: that Supabase's PostgREST agrees with the fake on
every edge. It proves the two repositories agree with each other, which is the
property the application depends on.
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
from typing import Any, Dict, List
from urllib.parse import parse_qsl, unquote, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging  # noqa: E402

logging.disable(logging.ERROR)

import httpx  # noqa: E402

from db.repository import JsonRepository  # noqa: E402
from db.sql_repository import SqlRepository  # noqa: E402

from suite_guard import note_caller, report_unrun  # noqa: E402

_passed = _failed = 0
#: Which test functions actually recorded a check. See suite_guard.
_ran: set = set()


def check(name: str, ok: bool, detail: str = "") -> None:
    global _passed, _failed
    note_caller(_ran)
    if ok:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name} {detail}")


# ---------------------------------------------------------------------------
# A small PostgREST, enough to serve what SqlRepository sends.
# ---------------------------------------------------------------------------
class FakePostgrest:
    """Rows of (collection, id, doc), queried the way PostgREST queries them."""

    def __init__(self) -> None:
        self.rows: List[Dict[str, Any]] = []

    def _matches(self, row: Dict[str, Any], filters: List[tuple]) -> bool:
        for key, raw in filters:
            if key in ("select", "limit", "order"):
                continue
            op, _, operand = raw.partition(".")
            if key == "collection":
                actual = row["collection"]
            elif key == "id":
                actual = row["id"]
            elif key.startswith("doc->>"):
                actual = row["doc"].get(unquote(key[len("doc->>"):]))
            else:
                return False

            if op == "is" and operand == "null":
                if actual is not None:
                    return False
            elif op == "eq":
                # PostgREST compares `->>` as text, so compare as text here
                # too -- matching 3 against "3" is the behaviour being tested.
                if actual is None:
                    return False
                rendered = (
                    "true" if actual is True
                    else "false" if actual is False
                    else str(actual)
                )
                if rendered != operand:
                    return False
            else:
                return False
        return True

    def handle(self, request: httpx.Request) -> httpx.Response:
        parsed = urlparse(str(request.url))
        filters = parse_qsl(parsed.query, keep_blank_values=True)
        params = dict(filters)
        method = request.method

        if method == "POST":
            body = json.loads(request.content)
            # Enforce the primary key, as the real table does.
            #
            # This used to append unconditionally, which made the fake more
            # permissive than Postgres on the one behaviour that mattered.
            # A second write to the same (collection, id) passed here and
            # returned 409 in production -- which is how a recruiter
            # changing their verdict from advance to reject came to 500 on
            # the live service while every test was green. A fake that is
            # kinder than the real thing is worse than no fake.
            prefer = request.headers.get("Prefer", "")
            upserting = "resolution=merge-duplicates" in prefer
            existing = next(
                (
                    r
                    for r in self.rows
                    if r["collection"] == body["collection"] and r["id"] == body["id"]
                ),
                None,
            )
            if existing is not None:
                if not upserting:
                    # PostgREST surfaces the unique violation as a 409.
                    return httpx.Response(
                        409, json={"code": "23505", "message": "duplicate key value"}
                    )
                existing["doc"] = body["doc"]
                return httpx.Response(200, json=[body])
            self.rows.append(
                {"collection": body["collection"], "id": body["id"], "doc": body["doc"]}
            )
            return httpx.Response(201, json=[body])

        selected = [r for r in self.rows if self._matches(r, filters)]

        if method == "GET":
            order = params.get("order")
            if order:
                field, _, rest = order.partition(".")
                field = unquote(field[len("doc->>"):]) if field.startswith("doc->>") else field
                descending = rest.startswith("desc")
                selected.sort(
                    key=lambda r: (r["doc"].get(field) is None, r["doc"].get(field) or ""),
                    reverse=descending,
                )
            if params.get("limit"):
                selected = selected[: int(params["limit"])]
            return httpx.Response(200, json=[{"doc": r["doc"]} for r in selected])

        if method == "PATCH":
            body = json.loads(request.content)
            for r in selected:
                r["doc"] = body["doc"]
            return httpx.Response(200, json=[{"doc": r["doc"]} for r in selected])

        if method == "DELETE":
            for r in selected:
                self.rows.remove(r)
            return httpx.Response(200, json=[{"doc": r["doc"]} for r in selected])

        return httpx.Response(405)


# ---------------------------------------------------------------------------
# One contract, run against each implementation.
# ---------------------------------------------------------------------------
async def contract(repo, label: str) -> None:
    C = "widgets"

    await repo.insert(C, {"id": "a", "owner": "u1", "name": "Alpha", "rank": 2, "live": True})
    await repo.insert(C, {"id": "b", "owner": "u1", "name": "Beta", "rank": 1, "live": False})
    await repo.insert(C, {"id": "c", "owner": "u2", "name": "Gamma", "rank": 3, "live": True})
    await repo.insert(C, {"id": "d", "owner": None, "name": "Orphan", "rank": 4, "live": True})

    # --- insert vs upsert ------------------------------------------------
    # The two backends used to disagree here and only production was wrong:
    # in memory insert() overwrote silently, while the primary key rejected
    # the second write and the caller got a 500. A recruiter changing their
    # verdict hit exactly that, live.
    duplicated = None
    try:
        await repo.insert(C, {"id": "a", "owner": "u1", "name": "Clobber"})
    except Exception as exc:  # noqa: BLE001
        duplicated = exc
    check(f"{label}: insert REFUSES a duplicate id", duplicated is not None,
          "it overwrote instead, which is what hid the bug")
    still = await repo.get(C, "a")
    check(f"{label}: the original survives a refused insert",
          still is not None and still["name"] == "Alpha", str(still))

    await repo.upsert(C, {"id": "a", "owner": "u1", "name": "Replaced", "rank": 2, "live": True})
    replaced = await repo.get(C, "a")
    check(f"{label}: upsert REPLACES it",
          replaced is not None and replaced["name"] == "Replaced", str(replaced))

    await repo.upsert(C, {"id": "fresh", "owner": "u9", "name": "New", "rank": 9, "live": True})
    made = await repo.get(C, "fresh")
    check(f"{label}: upsert creates when absent", made is not None and made["name"] == "New")
    await repo.delete(C, "fresh")
    await repo.upsert(C, {"id": "a", "owner": "u1", "name": "Alpha", "rank": 2, "live": True})

    got = await repo.get(C, "a")
    check(f"{label}: get returns the document", got is not None and got["name"] == "Alpha", str(got))

    check(f"{label}: get of a missing id is None", await repo.get(C, "zzz") is None)

    mine = await repo.find(C, where={"owner": "u1"})
    check(f"{label}: find filters by field", len(mine) == 2, f"got {len(mine)}")

    # The IDOR fixed elsewhere in this codebase came from treating an absent
    # owner as a wildcard, so the two backends must agree that it is a value.
    orphans = await repo.find(C, where={"owner": None})
    check(f"{label}: find matches an explicit null owner", len(orphans) == 1, f"got {len(orphans)}")

    live = await repo.find(C, where={"live": True})
    check(f"{label}: find handles booleans", len(live) == 3, f"got {len(live)}")

    ordered = await repo.find(C, order_by="rank", descending=False)
    ranks = [d["rank"] for d in ordered]
    check(f"{label}: find orders ascending", ranks == [1, 2, 3, 4], str(ranks))

    ordered_desc = await repo.find(C, order_by="rank", descending=True)
    check(
        f"{label}: find orders descending",
        [d["rank"] for d in ordered_desc] == [4, 3, 2, 1],
        str([d["rank"] for d in ordered_desc]),
    )

    limited = await repo.find(C, order_by="rank", descending=False, limit=2)
    check(f"{label}: find honours limit", len(limited) == 2, f"got {len(limited)}")

    updated = await repo.update(C, "a", {"name": "Alpha II"})
    check(f"{label}: update merges and returns", updated and updated["name"] == "Alpha II", str(updated))
    reread = await repo.get(C, "a")
    check(f"{label}: update persisted", reread["name"] == "Alpha II", str(reread))
    check(f"{label}: update preserved untouched fields", reread.get("owner") == "u1", str(reread))

    check(f"{label}: update of a missing id is None", await repo.update(C, "zzz", {"x": 1}) is None)

    check(f"{label}: count matches find", await repo.count(C, where={"owner": "u1"}) == 2)

    check(f"{label}: delete reports success", await repo.delete(C, "b") is True)
    check(f"{label}: deleted document is gone", await repo.get(C, "b") is None)
    check(f"{label}: delete of a missing id is False", await repo.delete(C, "b") is False)

    check(f"{label}: other collections are unaffected", await repo.find("other") == [])

    # --- the patterns the platform added after this contract was written ---
    #
    # Every one of these is used by a route today and none was covered. On the
    # SQL backend they become a PostgREST query string, and a disagreement
    # between the two implementations here surfaces as data that silently
    # cannot be found -- which is the failure mode this whole file exists for.

    # Two fields at once: the recruiter drawer reads reviews by attempt AND
    # org, so a cross-org read cannot be arranged by guessing an attempt id.
    await repo.insert(C, {"id": "pair-1", "owner": "u1", "tenant": "org-a", "rank": 7})
    await repo.insert(C, {"id": "pair-2", "owner": "u1", "tenant": "org-b", "rank": 7})
    both = await repo.find(C, where={"owner": "u1", "tenant": "org-a"})
    check(f"{label}: two fields in a where are ANDed",
          [d["id"] for d in both] == ["pair-1"], str([d["id"] for d in both]))
    check(f"{label}: a non-matching second field excludes the row",
          await repo.find(C, where={"owner": "u1", "tenant": "org-zz"}) == [])

    # The audit log builds a composite id: org, an ISO timestamp, the action
    # and the target, joined with colons. It therefore carries ':' and '.',
    # which have meaning in a URL -- and on the SQL backend the id goes into
    # one.
    awkward = "org-1:2026-12-13T05:30:00.164356Z:assessment.created:ass-9"
    await repo.insert(C, {"id": awkward, "owner": "u1", "rank": 8})
    got = await repo.get(C, awkward)
    check(f"{label}: an id with colons and dots round-trips",
          got is not None and got["id"] == awkward, str(got))
    check(f"{label}: and is findable by a field",
          any(d["id"] == awkward for d in await repo.find(C, where={"rank": 8})))
    check(f"{label}: and deletable", await repo.delete(C, awkward) is True)

    # Invites are looked up by a 64-character hex digest, and nothing else
    # about the row is known at that point.
    digest = "f" * 64
    await repo.insert(C, {"id": "inv-1", "token_hash": digest, "rank": 9})
    found = await repo.find(C, where={"token_hash": digest})
    check(f"{label}: a row is findable by a long opaque field",
          [d["id"] for d in found] == ["inv-1"], str(found))
    check(f"{label}: a wrong digest finds nothing",
          await repo.find(C, where={"token_hash": "a" * 64}) == [])


async def main() -> int:
    print("\n[CONTRACT] JsonRepository (real files)")
    tmp = tempfile.mkdtemp(prefix="repo-contract-")
    try:
        import db.repository as repo_mod
        from pathlib import Path

        original = repo_mod.PLATFORM_DIR
        repo_mod.PLATFORM_DIR = Path(tmp)
        try:
            # base_dir passed explicitly as well as patched. The patch alone
            # did nothing for years: JsonRepository bound PLATFORM_DIR as a
            # DEFAULT ARGUMENT, evaluated once at import, so every run of
            # this contract seeded its widgets into the real data/platform.
            # The constructor now resolves it at call time; passing it here
            # too means this test cannot be re-broken by that mistake.
            await contract(JsonRepository(base_dir=Path(tmp)), "json")
        finally:
            repo_mod.PLATFORM_DIR = original
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n[CONTRACT] SqlRepository (in-memory PostgREST)")
    fake = FakePostgrest()
    sql = SqlRepository(
        "https://project.supabase.co",
        "service-key",
        transport=httpx.MockTransport(fake.handle),
    )
    await contract(sql, "sql")

    print("\n" + "=" * 70)
    report_unrun(globals(), _ran)

    print(f"RESULTS: {_passed} passed, {_failed} failed")
    print("=" * 70)
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
