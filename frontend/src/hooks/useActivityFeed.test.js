import { renderHook, act, waitFor } from '@testing-library/react';
import useActivityFeed from './useActivityFeed';
import { apiFetch } from '../config/api';

jest.mock('../config/api', () => ({
  API_ENDPOINTS: { activity: '/api/activity' },
  apiFetch: jest.fn(),
}));

/**
 * The poll that tells the app its data changed.
 *
 * What matters here is what it does *not* do: it does not report the history
 * it finds on its first look as news, it does not keep polling a tab nobody is
 * looking at, and it does not raise anything for activity that did not change
 * any data.
 */

const ev = (id, type = 'sync.completed') => ({ id, event_type: type, summary: `e${id}` });

function hidden(value) {
  Object.defineProperty(document, 'visibilityState', { value, configurable: true });
}

beforeEach(() => {
  apiFetch.mockReset();
  hidden('visible');
});

describe('useActivityFeed', () => {
  it('treats the first poll as establishing a position, not as news', async () => {
    apiFetch.mockResolvedValue({ events: [ev(7), ev(6)] });

    const { result } = renderHook(() => useActivityFeed({ pollMs: 100000 }));

    await waitFor(() => expect(apiFetch).toHaveBeenCalled());
    // Events that already existed when the tab opened are history.
    expect(result.current.dataVersion).toBe(0);
    expect(result.current.lastSync).toBeNull();
  });

  it('reports a sync that happens after it started watching', async () => {
    apiFetch
      .mockResolvedValueOnce({ events: [ev(7)] })      // priming
      .mockResolvedValueOnce({ events: [ev(9)] });     // new

    const { result } = renderHook(() => useActivityFeed({ pollMs: 100000 }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));

    await act(async () => { await result.current.refresh(); });

    expect(result.current.dataVersion).toBe(1);
    expect(result.current.lastSync.id).toBe(9);
  });

  it('asks only for what it has not seen', async () => {
    apiFetch
      .mockResolvedValueOnce({ events: [ev(7), ev(6)] })
      .mockResolvedValueOnce({ events: [] });

    const { result } = renderHook(() => useActivityFeed({ pollMs: 100000 }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));
    // The first call has no cursor; it is establishing one.
    expect(apiFetch).toHaveBeenNthCalledWith(1, '/api/activity');

    await act(async () => { await result.current.refresh(); });
    // The cursor is the highest id seen, so nothing can be missed or repeated.
    expect(apiFetch).toHaveBeenNthCalledWith(2, '/api/activity?since_id=7');
  });

  it('still advances the cursor on an org with no activity at all', async () => {
    apiFetch.mockResolvedValue({ events: [] });

    const { result } = renderHook(() => useActivityFeed({ pollMs: 100000 }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));
    await act(async () => { await result.current.refresh(); });

    expect(apiFetch).toHaveBeenNthCalledWith(2, '/api/activity?since_id=0');
  });

  it('ignores activity that did not change any data', async () => {
    apiFetch
      .mockResolvedValueOnce({ events: [ev(1)] })
      .mockResolvedValueOnce({ events: [ev(5, 'close.run'), ev(4, 'sync.failed')] });

    const { result } = renderHook(() => useActivityFeed({ pollMs: 100000 }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));
    await act(async () => { await result.current.refresh(); });

    // A failed sync changed nothing, and a close run is not this data.
    expect(result.current.dataVersion).toBe(0);
  });

  it('does not poll a tab nobody is looking at', async () => {
    hidden('hidden');
    apiFetch.mockResolvedValue({ events: [] });
    jest.useFakeTimers();
    try {
      renderHook(() => useActivityFeed({ pollMs: 1000 }));
      // The priming call still happens on mount; the interval does not fire.
      const afterMount = apiFetch.mock.calls.length;
      act(() => { jest.advanceTimersByTime(10000); });
      expect(apiFetch.mock.calls.length).toBe(afterMount);
    } finally {
      jest.useRealTimers();
    }
  });

  it('does nothing at all when disabled', () => {
    renderHook(() => useActivityFeed({ enabled: false }));
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it('survives a failed poll without reporting anything', async () => {
    apiFetch
      .mockResolvedValueOnce({ events: [ev(1)] })
      .mockRejectedValueOnce(new Error('offline'));

    const { result } = renderHook(() => useActivityFeed({ pollMs: 100000 }));
    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));
    await act(async () => { await result.current.refresh(); });

    expect(result.current.dataVersion).toBe(0);
  });
});
