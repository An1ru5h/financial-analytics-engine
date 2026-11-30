import { useCallback, useEffect, useRef, useState } from 'react';
import { API_ENDPOINTS, apiFetch } from '../config/api';

/**
 * Tells the app when the server is still waking up, so a cold start reads as
 * a cold start rather than as a broken page.
 *
 * The hosted free tier spins the web service down after about 15 minutes
 * idle. The next request then waits 30-60 seconds for the container to come
 * back. Nothing was wrong with that wait except that nothing said so: the
 * reader saw a pulsing skeleton that looked identical to a hang.
 *
 * What it will not do is guess. The probe is `/api/health/live`, which
 * answers without touching the database, so a slow reply means the server
 * process is still starting. It does not report "waking" because an *answer*
 * is slow -- a question can take a while because the model is thinking, and
 * blaming that on the host would be a different kind of lie. `recheck()`
 * exists so a caller whose own request is dragging can ask the question
 * properly, by probing, instead of assuming.
 */

/** How long the server may stay silent before we say anything at all. */
export const SLOW_AFTER_MS = 3000;

/**
 * A cold start on the free tier runs to about a minute, so the probe has to
 * outlast one. Giving up at 30s would report a healthy-but-slow server as
 * unreachable.
 */
export const PROBE_TIMEOUT_MS = 75000;

export default function useServerWakeup({
  enabled = true,
  slowAfterMs = SLOW_AFTER_MS,
  timeoutMs = PROBE_TIMEOUT_MS,
} = {}) {
  // 'idle' before anything is known, 'checking' while a probe is in flight
  // and still within its grace period, 'waking' once it has been slow enough
  // to be worth saying, 'ready' when the server answered, 'unreachable' when
  // it did not.
  const [status, setStatus] = useState('idle');
  const inFlight = useRef(false);
  const timer = useRef(null);
  const alive = useRef(true);

  const clearTimer = () => {
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
  };

  const probe = useCallback(async () => {
    // One probe at a time. A second would not learn anything the first is
    // not already about to find out, and on a sleeping host it would add
    // another request to the queue the cold container has to work through.
    if (inFlight.current) return;
    inFlight.current = true;

    setStatus((s) => (s === 'ready' ? 'ready' : 'checking'));
    clearTimer();
    timer.current = setTimeout(() => {
      if (alive.current) setStatus('waking');
    }, slowAfterMs);

    try {
      await apiFetch(API_ENDPOINTS.healthLive, { timeoutMs });
      if (alive.current) setStatus('ready');
    } catch {
      // Includes the timeout. After that long the honest word is
      // "unreachable", not "waking": we waited out a cold start and got
      // nothing.
      if (alive.current) setStatus('unreachable');
    } finally {
      clearTimer();
      inFlight.current = false;
    }
  }, [slowAfterMs, timeoutMs]);

  useEffect(() => {
    alive.current = true;
    if (enabled) probe();
    return () => {
      alive.current = false;
      clearTimer();
    };
  }, [enabled, probe]);

  return {
    status,
    isWaking: status === 'waking',
    isUnreachable: status === 'unreachable',
    recheck: probe,
  };
}
