import React from 'react';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import ConnectorsHub from './ConnectorsHub';
import { apiFetch } from '../../config/api';

jest.mock('../../config/api', () => ({
  API_ENDPOINTS: {
    connectors: '/api/connectors',
    sources: '/api/sources',
    testSource: '/api/sources/test',
    sourceById: (id) => `/api/sources/${id}`,
    sourceTest: (id) => `/api/sources/${id}/test`,
    sourceTables: (id) => `/api/sources/${id}/tables`,
    sourceSchedule: (id) => `/api/sources/${id}/schedule`,
    sourceSync: (id) => `/api/sources/${id}/sync`,
    sourceWriteEnable: (id) => `/api/sources/${id}/write-enable`,
    quickbooksConnect: '/api/sources/quickbooks/connect',
    uploadDataset: '/api/ingestion/dataset',
    datasets: '/api/datasets',
  },
  apiFetch: jest.fn(),
  apiUpload: jest.fn(),
}));

const sqlFields = [
  { key: 'name', label: 'Connection name', type: 'text', required: false, max_length: 100 },
  { key: 'host', label: 'Host', type: 'text', required: true, max_length: 255 },
  { key: 'port', label: 'Port', type: 'number', required: false, default: 5432, max_length: 255 },
  { key: 'database', label: 'Database', type: 'text', required: true, max_length: 255 },
  { key: 'password', label: 'Password', type: 'password', required: false, max_length: 1024 },
];

const spec = (over) => ({
  status: 'available',
  available: true,
  unavailable_reason: null,
  kinds: [over.id],
  permissions: ['Read tables'],
  capabilities: [],
  fields: [],
  multiple: true,
  security_note: null,
  connections: [],
  ...over,
});

const conn = (over) => ({
  id: 1,
  name: 'GL',
  kind: 'postgres',
  connector_id: 'postgres',
  status: 'connected',
  status_detail: null,
  host: 'db.internal',
  database: 'gl',
  dataset_count: 0,
  built_in: false,
  write_enabled: false,
  has_credentials: true,
  schedule: null,
  ...over,
});

function catalog({ pgConnections = [], qboAvailable = true } = {}) {
  return {
    categories: [
      { id: 'database', label: 'Databases' },
      { id: 'accounting', label: 'Accounting' },
      { id: 'sample', label: 'Sample data' },
    ],
    viewer: { role: 'owner', can_manage_permissions: true },
    connectors: [
      spec({
        id: 'postgres', name: 'PostgreSQL', category: 'database', auth_type: 'credentials',
        description: 'Query Postgres', fields: sqlFields,
        capabilities: ['test', 'tables', 'schedule', 'write', 'edit'], connections: pgConnections,
      }),
      spec({
        id: 'quickbooks', name: 'QuickBooks Online', category: 'accounting', auth_type: 'oauth2',
        description: 'Accounting data', available: qboAvailable,
        unavailable_reason: qboAvailable ? null : 'QuickBooks is not configured.',
      }),
      spec({
        id: 'sample', name: 'Sample data', category: 'sample', auth_type: 'built_in', description: 'Demo',
        connections: [conn({ id: 99, name: 'Sample Data', kind: 'sample', connector_id: 'sample', built_in: true })],
      }),
      spec({ id: 'xero', name: 'Xero', category: 'accounting', auth_type: 'none', status: 'planned', available: false, description: 'Xero ledger' }),
    ],
  };
}

const user = { uid: 'u1', email: 'a@b.c' };

function routeApi(routes) {
  apiFetch.mockImplementation((url, opts = {}) => {
    const key = `${opts.method || 'GET'} ${url}`;
    const handler = routes[key];
    if (!handler) return Promise.reject(new Error(`unmocked ${key}`));
    return Promise.resolve(typeof handler === 'function' ? handler(opts) : handler);
  });
}

beforeEach(() => {
  apiFetch.mockReset();
});

test('shows connections, available connectors and planned ones without a connect action', async () => {
  routeApi({ 'GET /api/connectors': catalog() });
  render(<ConnectorsHub user={user} />);

  expect(await screen.findByText('Your connections')).toBeInTheDocument();
  expect(screen.getByText('Sample Data')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Connect: PostgreSQL' })).toBeEnabled();

  const planned = screen.getByRole('region', { name: 'Planned' });
  expect(within(planned).getByText('Xero')).toBeInTheDocument();
  expect(within(planned).queryByRole('button')).toBeNull();
});

test('an unconfigured connector is shown as unavailable and cannot be started', async () => {
  routeApi({ 'GET /api/connectors': catalog({ qboAvailable: false }) });
  render(<ConnectorsHub user={user} />);
  expect(await screen.findByText('QuickBooks is not configured.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Connect: QuickBooks Online' })).toBeDisabled();
});

test('search and status filters narrow the list', async () => {
  routeApi({ 'GET /api/connectors': catalog() });
  render(<ConnectorsHub user={user} />);
  await screen.findByText('Your connections');

  fireEvent.change(screen.getByLabelText('Search connectors'), { target: { value: 'quick' } });
  expect(screen.getByText('QuickBooks Online')).toBeInTheDocument();
  expect(screen.queryByText('PostgreSQL')).toBeNull();

  fireEvent.change(screen.getByLabelText('Search connectors'), { target: { value: 'zzz' } });
  expect(screen.getByText(/No connectors match/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));

  fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'connected' } });
  expect(screen.queryByRole('region', { name: 'Available connectors' })).toBeNull();
  expect(screen.getByText('Sample Data')).toBeInTheDocument();
});

test('connect flow: review access, validate, surface a failed test, then connect', async () => {
  let created = false;
  routeApi({
    'GET /api/connectors': () => catalog({ pgConnections: created ? [conn()] : [] }),
    'POST /api/sources/test': ({ body }) =>
      body.password === 'right'
        ? { success: true, message: 'Connected.' }
        : { success: false, message: 'FATAL: password authentication failed' },
    'POST /api/sources': () => {
      created = true;
      return { id: 1, name: 'GL', status: 'connected', test_result: { success: true } };
    },
  });
  const onDataChanged = jest.fn();
  render(<ConnectorsHub user={user} onDataChanged={onDataChanged} />);

  fireEvent.click(await screen.findByRole('button', { name: 'Connect: PostgreSQL' }));
  const dialog = screen.getByRole('dialog', { name: 'Connect PostgreSQL' });
  expect(within(dialog).getByText('Read tables')).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Continue' }));

  // Required fields are enforced before anything is sent.
  fireEvent.click(within(dialog).getByRole('button', { name: 'Connect' }));
  expect(within(dialog).getByText('Host is required.')).toBeInTheDocument();
  expect(apiFetch).not.toHaveBeenCalledWith('/api/sources/test', expect.anything());

  fireEvent.change(within(dialog).getByLabelText(/Host/), { target: { value: 'db.internal' } });
  fireEvent.change(within(dialog).getByLabelText(/Database/), { target: { value: 'gl' } });
  fireEvent.change(within(dialog).getByLabelText('Password'), { target: { value: 'wrong' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Connect' }));

  expect(await within(dialog).findByText('FATAL: password authentication failed')).toBeInTheDocument();
  expect(within(dialog).getByRole('button', { name: 'Save anyway' })).toBeInTheDocument();

  fireEvent.change(within(dialog).getByLabelText('Password'), { target: { value: 'right' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Connect' }));

  expect(await screen.findByText("Connected 'GL'.")).toBeInTheDocument();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(onDataChanged).toHaveBeenCalled();
  const createCall = apiFetch.mock.calls.find(([url, o]) => url === '/api/sources' && o?.method === 'POST');
  expect(createCall[1].body).toMatchObject({ kind: 'postgres', password: 'right', config: { host: 'db.internal', port: 5432 } });
});

test('a rejected-credentials connection prompts re-authentication', async () => {
  routeApi({
    'GET /api/connectors': catalog({
      pgConnections: [conn({ status: 'auth_required', status_detail: 'password authentication failed' })],
    }),
  });
  render(<ConnectorsHub user={user} />);
  expect(await screen.findByText('Authentication required')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Re-authenticate' }));
  const dialog = screen.getByRole('dialog', { name: 'Re-authenticate PostgreSQL' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save & test' }));
  expect(within(dialog).getByText('Enter the current password for this database user.')).toBeInTheDocument();
});

test('disconnect requires confirmation and then removes the connection', async () => {
  let removed = false;
  routeApi({
    'GET /api/connectors': () => catalog({ pgConnections: removed ? [] : [conn({ dataset_count: 2 })] }),
    'GET /api/sources/1/tables': [],
    'DELETE /api/sources/1': () => {
      removed = true;
      return { success: true, remote_access_revoked: null };
    },
  });
  render(<ConnectorsHub user={user} />);

  fireEvent.click(await screen.findByRole('button', { name: 'Manage GL' }));
  const panel = screen.getByRole('dialog', { name: 'GL' });
  fireEvent.click(within(panel).getByRole('button', { name: 'Disconnect' }));

  const confirm = screen.getByRole('alertdialog');
  expect(within(confirm).getByText(/remove its 2 datasets/)).toBeInTheDocument();
  expect(apiFetch).not.toHaveBeenCalledWith('/api/sources/1', expect.objectContaining({ method: 'DELETE' }));
  fireEvent.click(within(confirm).getByRole('button', { name: 'Disconnect' }));

  expect(await screen.findByText("Disconnected 'GL'.")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole('button', { name: 'Reconnect: PostgreSQL' })).toBeInTheDocument());
  expect(screen.getByText('Disconnected')).toBeInTheDocument();
});

test('an OAuth error returned from the provider is explained', async () => {
  routeApi({ 'GET /api/connectors': catalog() });
  const handled = jest.fn();
  render(<ConnectorsHub user={user} oauthResult={{ error: 'access_denied' }} onOAuthResultHandled={handled} />);
  expect(await screen.findByText(/declined access/)).toBeInTheDocument();
  expect(handled).toHaveBeenCalled();
});

test('a load failure offers a retry', async () => {
  apiFetch.mockRejectedValueOnce(Object.assign(new Error('Cannot reach the Sidwell server.'), { isNetworkError: true }));
  render(<ConnectorsHub user={user} />);
  expect(await screen.findByText('Cannot reach the Sidwell server.')).toBeInTheDocument();
  routeApi({ 'GET /api/connectors': catalog() });
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByText('Your connections')).toBeInTheDocument();
});

test('signed-out users are asked to sign in', () => {
  const onRequestSignIn = jest.fn();
  render(<ConnectorsHub user={null} onRequestSignIn={onRequestSignIn} />);
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
  expect(onRequestSignIn).toHaveBeenCalled();
  expect(apiFetch).not.toHaveBeenCalled();
});
