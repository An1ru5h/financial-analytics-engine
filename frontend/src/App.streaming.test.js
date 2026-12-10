import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

/**
 * The fallback from the streaming endpoint to the plain one.
 *
 * This is the demo-risk control in the whole streaming change: if SSE
 * misbehaves -- a proxy that buffers it, a browser without a readable body,
 * streaming switched off server-side -- the reader should lose the typing
 * animation and nothing else. Hoping that works is not the same as testing
 * it, so it is tested.
 */

// Plain functions, not jest.fn(): react-scripts sets jest's `resetMocks: true`,
// which strips implementations from every jest.fn() before each test. A mocked
// firebase call would then return undefined, and App's
// `completeCustomTokenSignIn().catch(...)` would throw on mount.
jest.mock('./firebase', () => ({
  onAuthUserChange: (cb) => {
    cb(null);
    return () => {};
  },
  completeCustomTokenSignIn: () => Promise.resolve(null),
  getIdToken: () => Promise.resolve(null),
}));

jest.mock('react-markdown', () => ({
  __esModule: true,
  default: ({ children }) => children,
}));
jest.mock('remark-gfm', () => ({ __esModule: true, default: () => {} }));

jest.mock('./config/api', () => ({
  API_ENDPOINTS: {
    chat: '/api/chat/message',
    chatStream: '/api/chat/stream',
    history: '/api/chat/history',
    conversations: '/api/chat/conversations',
    datasets: '/api/datasets',
    me: '/api/me',
  },
  apiFetch: jest.fn(),
  apiStream: jest.fn(),
  apiUpload: jest.fn(),
  apiDownload: jest.fn(),
}));

// jsdom does not implement scrollIntoView, and App scrolls to the newest
// message on every change. A plain no-op rather than a jest.fn(), for the
// resetMocks reason above.
window.HTMLElement.prototype.scrollIntoView = () => {};

// eslint-disable-next-line import/first
import App from './App';
// eslint-disable-next-line import/first
import { apiFetch, apiStream, API_ENDPOINTS } from './config/api';

const ANSWER = {
  text: 'Operating expenses are over budget in Technology.',
  data: { total_variance: 200 },
  plan: { analysis: 'variance' },
  pushdown_sql: 'SELECT 1',
  audit_metadata: { execution_mode: 'Direct SQL Pushdown', trace_id: 'T-1' },
  evidence: 'Ran a variance analysis.',
};

function ask(question = 'Why is opex up?') {
  // The home screen is the quarter review now; open the chat first.
  if (!screen.queryByLabelText('Ask Sidwell a question')) {
    fireEvent.click(screen.getAllByTitle('Ask Sidwell')[0]);
  }
  const box = screen.getByLabelText('Ask Sidwell a question');
  fireEvent.change(box, { target: { value: question } });
  fireEvent.click(screen.getByLabelText('Send message'));
}

function chatPostCalls() {
  return apiFetch.mock.calls.filter(
    ([url, opts]) => url === API_ENDPOINTS.chat && opts && opts.method === 'POST'
  );
}

beforeEach(() => {
  jest.clearAllMocks();
  window.localStorage.clear();
  // Everything the app loads on mount; none of it is what these tests are about.
  apiFetch.mockResolvedValue([]);
});

describe('chat falls back to the plain endpoint', () => {
  it('when the stream fails before delivering anything', async () => {
    apiStream.mockRejectedValue(
      Object.assign(new Error('Cannot reach the Sidwell server.'), {
        status: 0,
        isNetworkError: true,
      })
    );
    apiFetch.mockImplementation((url, opts) =>
      url === API_ENDPOINTS.chat && opts && opts.method === 'POST'
        ? Promise.resolve(ANSWER)
        : Promise.resolve([])
    );

    render(<App />);
    ask();

    await waitFor(() => expect(chatPostCalls()).toHaveLength(1));
    expect(await screen.findByText(/over budget in Technology/)).toBeInTheDocument();
  });

  it('when streaming is turned off server-side (503)', async () => {
    apiStream.mockRejectedValue(
      Object.assign(new Error('Streaming is turned off in this deployment.'), { status: 503 })
    );
    apiFetch.mockImplementation((url, opts) =>
      url === API_ENDPOINTS.chat && opts && opts.method === 'POST'
        ? Promise.resolve(ANSWER)
        : Promise.resolve([])
    );

    render(<App />);
    ask();

    await waitFor(() => expect(chatPostCalls()).toHaveLength(1));
    expect(await screen.findByText(/over budget in Technology/)).toBeInTheDocument();
  });

  it('but not once the stream has started delivering events', async () => {
    // A stream that dies part-way must not be silently re-run: that would
    // bill a second model call and could show the answer twice.
    apiStream.mockImplementation(async (url, { onEvent }) => {
      onEvent({ type: 'token', content: 'Operating expenses ' });
      throw new Error('connection reset');
    });

    render(<App />);
    ask();

    await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument());
    expect(chatPostCalls()).toHaveLength(0);
    // What did arrive is kept rather than discarded.
    expect(screen.getByText(/Operating expenses/)).toBeInTheDocument();
  });

  it('and surfaces a failure as an alert when the fallback fails too', async () => {
    apiStream.mockRejectedValue(
      Object.assign(new Error('stream gone'), { status: 0, isNetworkError: true })
    );
    apiFetch.mockImplementation((url, opts) =>
      url === API_ENDPOINTS.chat && opts && opts.method === 'POST'
        ? Promise.reject(
            Object.assign(new Error('Cannot reach the Sidwell server.'), {
              status: 0,
              isNetworkError: true,
            })
          )
        : Promise.resolve([])
    );

    render(<App />);
    ask();

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent("This answer didn't finish");
  });
});

describe('a streamed answer', () => {
  it('renders the tokens and then the authoritative done text', async () => {
    apiStream.mockImplementation(async (url, { onEvent }) => {
      onEvent({ type: 'data', data: ANSWER.data });
      onEvent({ type: 'token', content: 'Operating expenses ' });
      onEvent({ type: 'token', content: 'are over budget.' });
      onEvent({ type: 'done', ...ANSWER, text: 'Operating expenses are over budget.' });
    });

    render(<App />);
    ask();

    expect(await screen.findByText(/Operating expenses are over budget\./)).toBeInTheDocument();
    // The stream served the answer, so the plain endpoint was never called.
    expect(chatPostCalls()).toHaveLength(0);
  });
});

describe("the user's own question", () => {
  it('stays on screen once the answer starts arriving', async () => {
    // Several events land before React applies the first update. The first
    // update used to overwrite the last message -- the question -- instead
    // of adding the answer after it.
    apiStream.mockImplementation(async (url, { onEvent }) => {
      onEvent({ type: 'stage', stage: 'routing', status: 'started' });
      onEvent({ type: 'plan', plan: ANSWER.plan });
      onEvent({ type: 'done', ...ANSWER });
    });

    render(<App />);
    ask('Why is opex up?');

    expect(await screen.findByText(/Operating expenses are over budget/)).toBeInTheDocument();
    const bubbles = screen.getAllByText('Why is opex up?').filter((el) => el.closest('.bg-blue-600'));
    expect(bubbles).toHaveLength(1);
  });
});
