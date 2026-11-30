import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ApiKeysModal from './ApiKeysModal';
import { apiFetch } from '../config/api';

jest.mock('../config/api', () => ({
  API_ENDPOINTS: {
    apiKeys: '/api/api-keys',
    apiKeyById: (id) => `/api/api-keys/${id}`,
    publicApiDocs: '/v1/docs',
  },
  apiFetch: jest.fn(),
}));

const KEY = {
  id: 3, name: 'NetSuite sync', prefix: 'sid_live_Ab3dE9', scopes: ['close:read', 'close:run'], status: 'active',
  created_by: 'Ana', created_at: '2026-11-22T10:00:00Z', expires_at: null, last_used_at: null, revoked_at: null,
};

beforeEach(() => apiFetch.mockReset());

test('creates a key, shows its secret once, and revokes only after confirming', async () => {
  apiFetch
    .mockResolvedValueOnce([])                                          // list
    .mockResolvedValueOnce({ ...KEY, secret: 'sid_live_Ab3dE9-the-rest-of-the-secret' })  // create
    .mockResolvedValueOnce([KEY])                                       // list
    .mockResolvedValueOnce({ ...KEY, status: 'revoked' })               // revoke
    .mockResolvedValueOnce([{ ...KEY, status: 'revoked' }]);            // list
  render(<ApiKeysModal isOpen onClose={() => {}} />);
  expect(await screen.findByText('No keys yet.')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'API reference' })).toHaveAttribute('href', '/v1/docs');

  fireEvent.change(screen.getByPlaceholderText(/NetSuite month-end sync/), { target: { value: 'NetSuite sync' } });
  fireEvent.click(screen.getByLabelText(/Open periods and run the close/));
  fireEvent.click(screen.getByRole('button', { name: 'Create key' }));
  await waitFor(() => expect(apiFetch).toHaveBeenCalledWith('/api/api-keys', {
    method: 'POST', body: { name: 'NetSuite sync', scopes: ['close:read', 'close:run'], expires_in_days: 90 },
  }));
  expect(await screen.findByLabelText('New API key')).toHaveValue('sid_live_Ab3dE9-the-rest-of-the-secret');
  expect(screen.getByText(/won’t be shown again/)).toBeInTheDocument();
  expect(await screen.findByText('sid_live_Ab3dE9…')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Revoke…' }));
  expect(apiFetch).not.toHaveBeenCalledWith('/api/api-keys/3', { method: 'DELETE' });
  fireEvent.click(screen.getByRole('button', { name: 'Revoke' }));
  await waitFor(() => expect(apiFetch).toHaveBeenCalledWith('/api/api-keys/3', { method: 'DELETE' }));
  expect(await screen.findByText('revoked')).toBeInTheDocument();
  expect(screen.queryByLabelText('New API key')).not.toBeInTheDocument();  // the secret goes with the key
});
