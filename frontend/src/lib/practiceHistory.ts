/**
 * practiceHistory — practice history that survives changing browsers.
 * Location: frontend/src/lib/practiceHistory.ts
 *
 * `sessionHistory.ts` keeps history in localStorage. That worked and was
 * scoped per user, and it still meant clearing site data, switching laptops
 * or opening a different browser silently erased everything, with nothing to
 * restore from. It also made an account nearly pointless for a candidate:
 * signing in bought them a history that behaved exactly like not signing in.
 *
 * This layer puts a signed-in user's history on the server and leaves the
 * browser store doing two jobs it is still the right tool for.
 *
 * **Anonymous practice stays local.** You can run a mock interview without an
 * account, and that history has nowhere else to live. Guests read and write
 * the same `guest` bucket as before.
 *
 * **The local store is also the outbox.** Every save writes locally first and
 * only then tries the server. If the request fails -- offline, instance
 * asleep, anything -- the result is already safe, and the next successful load
 * carries it up. So the thing that used to be the only copy is now the thing
 * that makes losing a copy hard.
 *
 * That one mechanism covers three cases that would otherwise each need their
 * own: migrating an existing user's history the first time they load after
 * this ships, recovering a save the server refused, and carrying history
 * across from a second browser the person had been practising in.
 *
 * ## Order
 *
 * Everything here returns sessions **oldest first**, which is what the browser
 * store returned and what every caller is built on: AnalyticsDashboard reads
 * `slice(-5).reverse()` for "recent" and treats `lastTwo[0]` as the earlier
 * score when working out whether someone is improving.
 *
 * The API returns newest first, because that is the order a cap has to be
 * applied in to keep the newest fifty. Handing that straight to the existing
 * callers would have reversed the trend arrow -- showing improvement as
 * decline and the other way round -- with nothing to see in the UI except a
 * number pointing the wrong way. So the flip happens here, once, rather than
 * being each caller's problem to remember.
 */

import { api } from "../api/client";
import {
  getSessions as getLocalSessions,
  saveSession as saveLocalSession,
  type StoredSession,
} from "./sessionHistory";

export type { StoredSession };

const BASE = "/api/v1/practice/sessions";

/** Server rows arrive in the same shape the browser store used. */
interface ServerListResponse {
  sessions: StoredSession[];
  max_kept: number;
}

/** Newest-first from the API becomes oldest-first for every caller. See Order. */
function oldestFirst(rows: StoredSession[] | undefined): StoredSession[] {
  return Array.isArray(rows) ? [...rows].reverse() : [];
}

/**
 * Sessions this browser holds that the server has not got.
 *
 * Compared by session_id, which identifies one interview. A row present in
 * both is left alone rather than re-sent: the server's copy is the one that
 * has been through its validation.
 */
function localOnly(local: StoredSession[], remote: StoredSession[]): StoredSession[] {
  const known = new Set(remote.map((s) => s.session_id));
  return local.filter((s) => s.session_id && !known.has(s.session_id));
}

/**
 * This user's practice history, newest first.
 *
 * Signed out, that is whatever is in the guest bucket. Signed in, it is the
 * server's answer -- and if this browser is holding sessions the server has
 * never seen, they are pushed up first so the answer includes them.
 *
 * If the server cannot be reached, returns the local copy rather than an empty
 * list. An empty history reads as "you have never practised", which is a
 * worse lie than a slightly stale one.
 */
export async function loadSessions(userId?: string | null): Promise<StoredSession[]> {
  if (!userId) return getLocalSessions(null);

  try {
    const { data } = await api.get<ServerListResponse>(BASE);
    const remote = oldestFirst(data?.sessions);

    const pending = localOnly(getLocalSessions(userId), remote);
    if (pending.length) {
      // The import response reports counts, not rows, so ask again rather than
      // guessing at the merged order.
      await api.post(`${BASE}/import`, { sessions: pending });
      const { data: merged } = await api.get<ServerListResponse>(BASE);
      const combined = oldestFirst(merged?.sessions);
      return combined.length ? combined : remote;
    }
    return remote;
  } catch {
    return getLocalSessions(userId);
  }
}

/**
 * Record one finished practice interview.
 *
 * Local first, deliberately. This runs immediately after an interview ends,
 * so it is the single worst moment to lose a result to a failed request.
 */
export async function recordSession(
  userId: string | null | undefined,
  session: StoredSession,
): Promise<void> {
  saveLocalSession(userId, session);
  if (!userId) return;

  try {
    await api.post(BASE, session);
  } catch {
    // Already saved locally; loadSessions will carry it up next time. Nothing
    // to tell the candidate, because nothing has been lost.
  }
}

/** How many sessions this user has. Signed-out users have none to show. */
export async function countSessions(userId?: string | null): Promise<number> {
  if (!userId) return 0;
  return (await loadSessions(userId)).length;
}
