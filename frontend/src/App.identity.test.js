import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';

/**
 * Who the app says you are.
 *
 * An unauthenticated visitor used to render as a signed-in owner: the account
 * menu read investor@sidwell.ai, and `me` was seeded with role "owner" and
 * can_manage_permissions, so Invite-teammate and API-keys appeared before
 * /api/me had answered -- and stayed for the whole session if the call failed,
 * because loadMe swallowed the error. The backend returns 401 to an anonymous
 * caller (AUTH_OPTIONAL=false), so a UI that claims an account is claiming
 * something the server has already refused.
 */

// Plain functions, not jest.fn(): react-scripts sets resetMocks, which would
// strip the implementations before each test.
let authCallback = null;
jest.mock('./firebase', () => ({
  onAuthUserChange: (cb) => {
    authCallback = cb;
    return () => {};
  },
  completeCustomTokenSignIn: () => Promise.resolve(null),
  getIdToken: () => Promise.resolve(null),
}));

jest.mock('react-markdown', () => ({ __esModule: true, default: ({ children }) => children }));
jest.mock('remark-gfm', () => ({ __esModule: true, default: () => {} }));

jest.mock('./config/api', () => ({
  API_ENDPOINTS: {
    chat: '/api/chat/message',
    chatStream: '/api/chat/stream',
    history: '/api/chat/history',
    conversations: '/api/chat/conversations',
    datasets: '/api/datasets',
    me: '/api/me',
    healthLive: '/api/health/live',
    activity: '/api/activity',
  },
  apiFetch: jest.fn(),
  apiStream: jest.fn(),
  apiUpload: jest.fn(),
  apiDownload: jest.fn(),
}));

window.HTMLElement.prototype.scrollIntoView = () => {};

// eslint-disable-next-line import/first
import App from './App';
// eslint-disable-next-line import/first
import { apiFetch, API_ENDPOINTS } from './config/api';

const unauthorized = () => {
  const e = new Error('Authentication required. Sign in and send a Firebase ID token.');
  e.status = 401;
  return e;
};

const openAccountMenu = () => fireEvent.click(screen.getByLabelText('Account menu'));

beforeEach(() => {
  authCallback = null;
  apiFetch.mockImplementation(async (url) => {
    if (url === API_ENDPOINTS.me) throw unauthorized();
    if (String(url).startsWith(API_ENDPOINTS.datasets)) return [];
    return [];
  });
});

test('an unauthenticated visitor is not shown an identity', async () => {
  render(<App />);
  await waitFor(() => expect(authCallback).not.toBeNull());
  await act(async () => { authCallback(null); });

  openAccountMenu();
  await waitFor(() => expect(screen.getAllByText('Not signed in').length).toBeGreaterThan(0));
  expect(screen.queryByText(/investor@sidwell\.ai/)).not.toBeInTheDocument();
  expect(screen.queryByText('Investor')).not.toBeInTheDocument();
});

test('owner-only actions are hidden until /api/me says so', async () => {
  render(<App />);
  await waitFor(() => expect(authCallback).not.toBeNull());
  await act(async () => { authCallback(null); });

  openAccountMenu();
  // /api/me returned 401, so no role is known: nothing elevated may show.
  await waitFor(() => expect(screen.getAllByText('Not signed in').length).toBeGreaterThan(0));
  expect(screen.queryByText('Invite teammate')).not.toBeInTheDocument();
  expect(screen.queryByText('API keys')).not.toBeInTheDocument();
});

test('a failed /api/me is admitted rather than papered over', async () => {
  render(<App />);
  await waitFor(() => expect(authCallback).not.toBeNull());
  await act(async () => { authCallback({ uid: 'u1', email: 'real@example.com', displayName: 'Real Person' }); });

  openAccountMenu();
  await waitFor(() => expect(screen.getByText(/Couldn’t load your account/)).toBeInTheDocument());
  // The signed-in identity is Firebase's and is shown; the org role is not
  // invented to fill the gap.
  expect(screen.getAllByText('Real Person').length).toBeGreaterThan(0);
  expect(screen.queryByText('Invite teammate')).not.toBeInTheDocument();
});

test('owner actions appear once the backend reports the role', async () => {
  apiFetch.mockImplementation(async (url) => {
    if (url === API_ENDPOINTS.me) {
      return { role: 'owner', email: 'real@example.com', name: 'Real Person', can_manage_permissions: true };
    }
    return [];
  });

  render(<App />);
  await waitFor(() => expect(authCallback).not.toBeNull());
  await act(async () => { authCallback({ uid: 'u1', email: 'real@example.com', displayName: 'Real Person' }); });

  openAccountMenu();
  await waitFor(() => expect(screen.getByText('Invite teammate')).toBeInTheDocument());
  expect(screen.getByText('API keys')).toBeInTheDocument();
  expect(screen.queryByText(/Couldn’t load your account/)).not.toBeInTheDocument();
});
