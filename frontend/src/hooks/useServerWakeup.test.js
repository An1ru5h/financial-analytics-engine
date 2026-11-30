import { renderHook, act, waitFor } from '@testing-library/react';
import useServerWakeup from './useServerWakeup';
import { apiFetch } from '../config/api';

jest.mock('../config/api', () => ({
  API_ENDPOINTS: { health: '/api/health', healthLive: '/api/health/live' },
  apiFetch: jest.fn(),
}));

/**
 * Telling a cold start apart from a hang.
 *
 * The rule here is restraint: say nothing for the first few seconds, because
 * most requests answer in that time and a "waking up" flash on every page
 * load would be noise that teaches the reader to ignore it. Only once the
 * server has actually been silent long enough is it worth saying.
 */

/** A promise the test resolves or rejects when it chooses. */
function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

beforeEach(() => {
  apiFetch.mockReset();
  jest.useFakeTimers();
});
afterEach(() => { jest.useRealTimers(); });

const settle = async () => { for (let i = 0; i < 4; i += 1) await Promise.resolve(); };

describe('useServerWakeup', () => {
  it('says nothing when the server answers promptly', async () => {
    apiFetch.mockResolvedValue({ status: 'ok' });

    const { result } = renderHook(() => useServerWakeup());
    await act(async () => { await settle(); });

    // Straight to ready: no "waking up" ever shown for a warm server.
    expect(result.current.status).toBe('ready');
    expect(result.current.isWaking).toBe(false);
  });

  it('holds its tongue for the first few seconds of a slow start', async () => {
    const d = deferred();
    apiFetch.mockReturnValue(d.promise);

    const { result } = renderHook(() => useServerWakeup({ slowAfterMs: 3000 }));
    await act(async () => { await settle(); });

    expect(result.current.status).toBe('checking');
    act(() => { jest.advanceTimersByTime(2999); });
    expect(result.current.isWaking).toBe(false);
  });

  it('says the server is waking once it has been silent long enough', async () => {
    const d = deferred();
    apiFetch.mockReturnValue(d.promise);

    const { result } = renderHook(() => useServerWakeup({ slowAfterMs: 3000 }));
    await act(async () => { await settle(); });
    act(() => { jest.advanceTimersByTime(3000); });

    expect(result.current.isWaking).toBe(true);
  });

  it('clears the notice when the slow server finally answers', async () => {
    const d = deferred();
    apiFetch.mockReturnValue(d.promise);

    const { result } = renderHook(() => useServerWakeup({ slowAfterMs: 3000 }));
    await act(async () => { await settle(); });
    act(() => { jest.advanceTimersByTime(3000); });
    expect(result.current.isWaking).toBe(true);

    await act(async () => { d.resolve({ status: 'ok' }); await settle(); });

    expect(result.current.status).toBe('ready');
    expect(result.current.isWaking).toBe(false);
  });

  it('calls it unreachable, not waking, when the probe fails', async () => {
    // After waiting out a cold start and getting nothing, "waking up" would
    // be a promise the page cannot keep.
    apiFetch.mockRejectedValue(Object.assign(new Error('timed out'), { isTimeout: true }));

    const { result } = renderHook(() => useServerWakeup());
    await act(async () => { await settle(); });

    expect(result.current.status).toBe('unreachable');
    expect(result.current.isUnreachable).toBe(true);
    expect(result.current.isWaking).toBe(false);
  });

  it('probes liveness, which does not touch the database', async () => {
    apiFetch.mockResolvedValue({});
    renderHook(() => useServerWakeup());
    await act(async () => { await settle(); });

    // /api/health would also wake Postgres, so a slow reply could not be
    // blamed on the web service alone.
    const [url] = apiFetch.mock.calls[0];
    expect(url).toBe('/api/health/live');
  });

  it('gives the probe longer than a cold start before giving up', async () => {
    apiFetch.mockResolvedValue({});
    renderHook(() => useServerWakeup());
    await act(async () => { await settle(); });

    const [, opts] = apiFetch.mock.calls[0];
    // A free-tier cold start runs to about a minute; a 30s limit would call a
    // healthy server unreachable.
    expect(opts.timeoutMs).toBeGreaterThanOrEqual(60000);
  });

  it('does nothing at all when disabled', () => {
    renderHook(() => useServerWakeup({ enabled: false }));
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it('will not stack a second probe on a server already struggling', async () => {
    const d = deferred();
    apiFetch.mockReturnValue(d.promise);

    const { result } = renderHook(() => useServerWakeup());
    await act(async () => { await settle(); });
    expect(apiFetch).toHaveBeenCalledTimes(1);

    await act(async () => { await result.current.recheck(); });

    // A queued second request only lengthens the cold container's backlog.
    expect(apiFetch).toHaveBeenCalledTimes(1);
  });

  it('can notice the server went back to sleep later in the session', async () => {
    // Render spins the service down after ~15 minutes idle, so a tab left
    // open hits a cold server again on its next question.
    apiFetch.mockResolvedValueOnce({ status: 'ok' });
    const { result } = renderHook(() => useServerWakeup({ slowAfterMs: 3000 }));
    await act(async () => { await settle(); });
    expect(result.current.status).toBe('ready');

    const d = deferred();
    apiFetch.mockReturnValue(d.promise);
    await act(async () => { result.current.recheck(); await settle(); });
    act(() => { jest.advanceTimersByTime(3000); });

    expect(result.current.isWaking).toBe(true);
  });
});
