/**
 * practiceHistory — the browser half of server-side practice history.
 * Location: frontend/src/lib/practiceHistory.test.ts
 *
 * Three things here fail quietly rather than loudly, which is why they are
 * what this file is about:
 *
 * 1. **Order.** The API returns newest first; every caller is built on oldest
 *    first. Get it wrong and AnalyticsDashboard shows improvement as decline,
 *    with nothing visibly broken -- just an arrow pointing the wrong way.
 * 2. **The outbox.** A save runs the instant an interview ends, the worst
 *    moment to lose a result. It has to land locally before the request is
 *    attempted, and survive the request failing.
 * 3. **Migration.** Everyone who has used the app already has history in
 *    localStorage. If it is not carried up on the first signed-in load, this
 *    change erases it for every existing user, which is the exact problem it
 *    was written to fix.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// vi.hoisted, because vi.mock is lifted above every const in this file and
// the factory would otherwise close over bindings that do not exist yet.
const { get, post } = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("../api/client", () => ({ api: { get, post } }));

import { countSessions, loadSessions, recordSession } from "./practiceHistory";
import { getSessions, saveSession, type StoredSession } from "./sessionHistory";

const USER = "user-1";

function session(id: string, date: string, score = 50): StoredSession {
  return {
    session_id: id,
    date,
    interview_type: "technical",
    engine_scores: { technical: score },
    questions_count: 3,
  };
}

/** What the API returns: newest first. */
function listResponse(sessions: StoredSession[]) {
  return { data: { sessions, max_kept: 50 } };
}

beforeEach(() => {
  localStorage.clear();
  get.mockReset();
  post.mockReset();
});

afterEach(() => {
  localStorage.clear();
});

describe("order", () => {
  it("hands callers oldest first, whatever order the API used", async () => {
    // Newest first, as /api/v1/practice/sessions returns it.
    get.mockResolvedValue(
      listResponse([
        session("newest", "2026-03-01T00:00:00+00:00", 90),
        session("middle", "2026-02-01T00:00:00+00:00", 80),
        session("oldest", "2026-01-01T00:00:00+00:00", 70),
      ]),
    );

    const got = await loadSessions(USER);

    expect(got.map((s) => s.session_id)).toEqual(["oldest", "middle", "newest"]);
  });

  it("keeps the trend pointing the right way", async () => {
    // AnalyticsDashboard reads lastTwo[0] as the EARLIER score. This person
    // improved from 40 to 90; a reversed list would report a collapse.
    get.mockResolvedValue(
      listResponse([
        session("later", "2026-02-01T00:00:00+00:00", 90),
        session("earlier", "2026-01-01T00:00:00+00:00", 40),
      ]),
    );

    const got = await loadSessions(USER);
    const series = got.map((s) => s.engine_scores.technical as number);

    expect(series).toEqual([40, 90]);
    expect(series[1]).toBeGreaterThan(series[0]);
  });
});

describe("signed out", () => {
  it("reads the guest bucket and never calls the server", async () => {
    saveLocal(null, session("guest-1", "2026-01-01T00:00:00+00:00"));

    const got = await loadSessions(null);

    expect(got.map((s) => s.session_id)).toEqual(["guest-1"]);
    expect(get).not.toHaveBeenCalled();
  });

  it("records a guest session locally without calling the server", async () => {
    await recordSession(null, session("guest-2", "2026-01-01T00:00:00+00:00"));

    expect(post).not.toHaveBeenCalled();
    expect(getSessions(null).map((s) => s.session_id)).toEqual(["guest-2"]);
  });

  it("reports no history for a signed-out visitor", async () => {
    saveLocal(null, session("guest-3", "2026-01-01T00:00:00+00:00"));

    // Practice done before signing in is not "your" history yet; the home
    // page must not greet an anonymous visitor with someone else's count.
    expect(await countSessions(null)).toBe(0);
    expect(get).not.toHaveBeenCalled();
  });
});

describe("migration", () => {
  it("carries history this browser has and the server does not", async () => {
    saveLocal(USER, session("only-local", "2026-01-01T00:00:00+00:00", 42));
    get
      .mockResolvedValueOnce(listResponse([]))
      .mockResolvedValueOnce(
        listResponse([session("only-local", "2026-01-01T00:00:00+00:00", 42)]),
      );
    post.mockResolvedValue({ data: { imported: 1, skipped: [], pruned: 0 } });

    const got = await loadSessions(USER);

    expect(post).toHaveBeenCalledTimes(1);
    const [url, body] = post.mock.calls[0];
    expect(url).toContain("/import");
    expect(body.sessions.map((s: StoredSession) => s.session_id)).toEqual(["only-local"]);
    expect(got.map((s) => s.session_id)).toEqual(["only-local"]);
  });

  it("does not re-import what the server already has", async () => {
    saveLocal(USER, session("shared", "2026-01-01T00:00:00+00:00"));
    get.mockResolvedValue(listResponse([session("shared", "2026-01-01T00:00:00+00:00")]));

    await loadSessions(USER);

    expect(post).not.toHaveBeenCalled();
  });

  it("sends only the sessions that are missing", async () => {
    saveLocal(USER, session("shared", "2026-01-01T00:00:00+00:00"));
    saveLocal(USER, session("mine-only", "2026-02-01T00:00:00+00:00"));
    get
      .mockResolvedValueOnce(listResponse([session("shared", "2026-01-01T00:00:00+00:00")]))
      .mockResolvedValueOnce(listResponse([]));
    post.mockResolvedValue({ data: { imported: 1, skipped: [], pruned: 0 } });

    await loadSessions(USER);

    const [, body] = post.mock.calls[0];
    expect(body.sessions.map((s: StoredSession) => s.session_id)).toEqual(["mine-only"]);
  });
});

describe("when the server cannot be reached", () => {
  it("falls back to the local copy rather than showing an empty history", async () => {
    saveLocal(USER, session("local-1", "2026-01-01T00:00:00+00:00"));
    get.mockRejectedValue(new Error("offline"));

    const got = await loadSessions(USER);

    // "You have never practised" is a worse lie than a stale list.
    expect(got.map((s) => s.session_id)).toEqual(["local-1"]);
  });

  it("keeps a just-finished interview even though the save failed", async () => {
    post.mockRejectedValue(new Error("502"));

    await recordSession(USER, session("just-finished", "2026-01-01T00:00:00+00:00"));

    expect(getSessions(USER).map((s) => s.session_id)).toEqual(["just-finished"]);
  });

  it("carries that result up on the next successful load", async () => {
    post.mockRejectedValueOnce(new Error("502"));
    await recordSession(USER, session("recovered", "2026-01-01T00:00:00+00:00"));

    get
      .mockResolvedValueOnce(listResponse([]))
      .mockResolvedValueOnce(
        listResponse([session("recovered", "2026-01-01T00:00:00+00:00")]),
      );
    post.mockResolvedValue({ data: { imported: 1, skipped: [], pruned: 0 } });

    const got = await loadSessions(USER);

    expect(got.map((s) => s.session_id)).toEqual(["recovered"]);
  });
});

describe("recording", () => {
  it("writes locally before it tries the server", async () => {
    // If the order were the other way round, a request that hung or threw
    // before the local write would lose the interview outright.
    let localAtPostTime: string[] = [];
    post.mockImplementation(() => {
      localAtPostTime = getSessions(USER).map((s) => s.session_id);
      return Promise.resolve({ data: {} });
    });

    await recordSession(USER, session("ordered", "2026-01-01T00:00:00+00:00"));

    expect(localAtPostTime).toEqual(["ordered"]);
  });

  it("sends the session to the server for a signed-in user", async () => {
    post.mockResolvedValue({ data: {} });

    await recordSession(USER, session("sent", "2026-01-01T00:00:00+00:00"));

    expect(post).toHaveBeenCalledTimes(1);
    const [url, body] = post.mock.calls[0];
    expect(url).toBe("/api/v1/practice/sessions");
    expect(body.session_id).toBe("sent");
  });
});

/** Seed the browser store the way the app would have. */
function saveLocal(userId: string | null, s: StoredSession) {
  saveSession(userId, s);
}
