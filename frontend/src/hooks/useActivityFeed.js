import { useCallback, useEffect, useRef, useState } from 'react';
import { API_ENDPOINTS, apiFetch } from '../config/api';

/**
 * How the app finds out that data changed underneath it.
 *
 * It polls /api/activity, which already exists, is org-scoped and authed, and
 * which run_pull already writes sync_completed and sync_failed rows to, each
 * carrying its row count. So there is no backend work at all to produce this
 * signal -- only to read it cheaply, which `since_id` does.
 *
 * Polling, not a server-sent stream. An activity firehose would need per-org
 * pub/sub, or database polling inside the generator (polling with extra
 * steps), and would hold a thread per open tab on a deployment pinned to one
 * worker. A 30-second poll of one indexed query is the cheaper, duller answer.
 *
 * Two things this is careful about:
 *
 * * **It stops when nobody is looking.** A tab left open for a week must not
 *   keep waking a free-tier backend, so polling pauses on
 *   `document.visibilityState === 'hidden'` and catches up on return. That
 *   matters specifically for unsupervised customer use.
 * * **`since_id`, not a timestamp.** Ids are monotonic, so a poll cannot miss
 *   an event that shares a second with another, and the response stays small
 *   however long the tab has been open.
 *
 * Returns the newest unseen events, a counter that increments whenever data
 * changed, and a manual `refresh`.
 */
export const ACTIVITY_POLL_MS = 30000;

/** Event types that mean the rows behind an answer or a preview have changed. */
const DATA_CHANGED = new Set(['sync.completed', 'sync_completed']);

export default function useActivityFeed({ enabled = true, pollMs = ACTIVITY_POLL_MS } = {}) {
  // Bumped only when something actually changed the data, so a consumer can
  // put it in a dependency array and refetch.
  const [dataVersion, setDataVersion] = useState(0);
  const [lastSync, setLastSync] = useState(null);
  const sinceRef = useRef(null);
  const busyRef = useRef(false);
  const liveRef = useRef(true);
  // The first poll only establishes where in the log we are. What it returns
  // is history, not news, so it raises no toast and invalidates nothing.
  const primedRef = useRef(false);

  const poll = useCallback(async () => {
    if (busyRef.current || !liveRef.current) return;
    busyRef.current = true;
    try {
      const since = sinceRef.current;
      const url = since == null
        ? API_ENDPOINTS.activity
        : `${API_ENDPOINTS.activity}?since_id=${since}`;
      const body = await apiFetch(url);
      const events = (body && body.events) || [];
      if (!liveRef.current) return;

      // Always advance the cursor, so even a poll whose events we ignore makes
      // the next one cheap. 0 for an org with no activity yet.
      sinceRef.current = events.length
        ? Math.max(since ?? 0, ...events.map((e) => e.id))
        : (since ?? 0);

      if (!primedRef.current) {
        primedRef.current = true;
        return;
      }

      const changed = events.filter((e) => DATA_CHANGED.has(e.event_type || e.type));
      if (changed.length) {
        // The API returns newest first, so the first one is the latest.
        setLastSync(changed[0]);
        setDataVersion((v) => v + 1);
      }
    } catch {
      // A failed poll is not worth telling anyone about: the next one is 30
      // seconds away, and this is a background nicety, not the user's request.
    } finally {
      busyRef.current = false;
    }
  }, []);

  useEffect(() => {
    liveRef.current = true;
    if (!enabled) return undefined;

    let timer = null;
    const tick = () => {
      if (document.visibilityState !== 'hidden') poll();
      timer = setTimeout(tick, pollMs);
    };
    // Establish the cursor straight away, then settle into the interval.
    poll();
    timer = setTimeout(tick, pollMs);

    const onVisible = () => { if (document.visibilityState === 'visible') poll(); };
    document.addEventListener('visibilitychange', onVisible);

    return () => {
      liveRef.current = false;
      if (timer) clearTimeout(timer);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [enabled, pollMs, poll]);

  return { dataVersion, lastSync, refresh: poll };
}
