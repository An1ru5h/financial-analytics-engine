import { apiFetch } from './api';

jest.mock('../firebase', () => ({ getIdToken: jest.fn().mockResolvedValue('tok') }));
jest.mock('./sse', () => ({ createSSEParser: jest.fn() }));

/**
 * Request timeouts.
 *
 * `fetch` never gives up on its own. Before this, a request to a sleeping or
 * wedged backend stayed pending for as long as the tab was open, and the
 * caller's loading state stayed on screen with nothing to explain it -- which
 * is what made a slow cold start look like a broken product.
 *
 * The distinction these tests protect: a timeout is a failure the reader
 * should be told about, while an abort the caller asked for is an expected
 * unwind and must stay an AbortError so no error bubble is shown for it.
 */

function abortError() {
  const err = new Error('The operation was aborted.');
  err.name = 'AbortError';
  return err;
}

/**
 * A fetch that never answers, but honours its signal the way the real one
 * does -- including rejecting straight away for a signal that was already
 * aborted before the call, which only listening for the event would miss.
 */
function stalling() {
  return jest.fn((url, init) => new Promise((_, reject) => {
    if (init.signal.aborted) {
      reject(abortError());
      return;
    }
    init.signal.addEventListener('abort', () => reject(abortError()));
  }));
}

/** Headers arrive, then the body never does. */
function stallingBody() {
  return jest.fn((url, init) => Promise.resolve({
    ok: true,
    status: 200,
    text: () => new Promise((_, reject) => {
      init.signal.addEventListener('abort', () => reject(abortError()));
    }),
  }));
}

const ok = (payload) => jest.fn().mockResolvedValue({
  ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(payload)),
});

// The timer is armed after `await getIdToken()`, so the microtask queue has to
// drain before advancing the clock or there is no timer to advance.
const settle = async () => { for (let i = 0; i < 4; i += 1) await Promise.resolve(); };

beforeEach(() => { jest.useFakeTimers(); });
afterEach(() => { jest.useRealTimers(); });

describe('apiFetch timeouts', () => {
  it('gives up on a server that never answers', async () => {
    global.fetch = stalling();

    const p = apiFetch('/api/thing', { timeoutMs: 30000 });
    const assertion = expect(p).rejects.toMatchObject({ isTimeout: true, status: 0 });
    await settle();
    jest.advanceTimersByTime(30000);
    await assertion;
  });

  it('says how long it waited and that the server may be starting up', async () => {
    global.fetch = stalling();

    const p = apiFetch('/api/thing', { timeoutMs: 5000 });
    const assertion = expect(p).rejects.toThrow(/did not respond within 5s.*starting up/s);
    await settle();
    jest.advanceTimersByTime(5000);
    await assertion;
  });

  it('also gives up when headers arrive and the body then stalls', async () => {
    // Clearing the timer once `fetch` resolved would miss this: the connection
    // is open and the server is answering, it just never finishes.
    global.fetch = stallingBody();

    const p = apiFetch('/api/thing', { timeoutMs: 1000 });
    const assertion = expect(p).rejects.toMatchObject({ isTimeout: true });
    await settle();
    jest.advanceTimersByTime(1000);
    await assertion;
  });

  it('waits the full window rather than failing early', async () => {
    global.fetch = stalling();

    const p = apiFetch('/api/thing', { timeoutMs: 30000 });
    const assertion = expect(p).rejects.toMatchObject({ isTimeout: true });
    await settle();
    jest.advanceTimersByTime(29999);
    await settle();
    // A cold start can take most of the window; abandoning a request that was
    // about to succeed would be worse than waiting.
    expect(jest.getTimerCount()).toBe(1);
    jest.advanceTimersByTime(1);
    await assertion;
  });

  it("keeps a caller's own abort an AbortError, not a timeout", async () => {
    global.fetch = stalling();
    const controller = new AbortController();

    const p = apiFetch('/api/thing', { signal: controller.signal });
    const assertion = expect(p).rejects.toMatchObject({ name: 'AbortError' });
    await settle();
    controller.abort();
    await assertion;

    // Nothing is reported to the reader for an abort they asked for.
    await p.catch((err) => expect(err.isTimeout).toBeUndefined());
  });

  it('fails immediately for a signal already aborted before the call', async () => {
    global.fetch = stalling();
    const controller = new AbortController();
    controller.abort();

    await expect(apiFetch('/api/thing', { signal: controller.signal }))
      .rejects.toMatchObject({ name: 'AbortError' });
  });

  it('still reports an unreachable server as a network error', async () => {
    // A DNS failure or CORS rejection is not a timeout, and saying "try again
    // in a moment" would be the wrong advice.
    global.fetch = jest.fn().mockRejectedValue(new TypeError('Failed to fetch'));

    const err = await apiFetch('/api/thing').catch((e) => e);
    expect(err.isNetworkError).toBe(true);
    expect(err.isTimeout).toBeUndefined();
    expect(err.message).toMatch(/Check your connection/);
  });

  it('leaves no timer running after a request succeeds', async () => {
    global.fetch = ok({ hello: 'world' });

    await expect(apiFetch('/api/thing')).resolves.toEqual({ hello: 'world' });
    // An uncleared timer would abort a connection this call no longer owns.
    expect(jest.getTimerCount()).toBe(0);
  });

  it('leaves no timer running after a request fails', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: false, status: 500, statusText: 'Server Error',
      text: () => Promise.resolve(JSON.stringify({ detail: 'boom' })),
    });

    await expect(apiFetch('/api/thing')).rejects.toThrow('boom');
    expect(jest.getTimerCount()).toBe(0);
  });

  it('passes an abort signal to fetch at all', async () => {
    global.fetch = ok({});
    await apiFetch('/api/thing');

    const [, init] = global.fetch.mock.calls[0];
    expect(init.signal).toBeInstanceOf(AbortSignal);
  });
});
