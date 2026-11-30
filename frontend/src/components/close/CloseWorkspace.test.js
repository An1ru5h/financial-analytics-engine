import React from 'react';
import { render, screen, fireEvent, within, waitFor } from '@testing-library/react';
import CloseWorkspace from './CloseWorkspace';
import { LedgerFilesPanel } from './LedgerSetup';
import WorkflowLibrary from './WorkflowLibrary';
import SuggestedPrompts from '../SuggestedPrompts';
import { apiFetch, apiUpload } from '../../config/api';

jest.mock('../../config/api', () => ({
  API_ENDPOINTS: {
    closeSources: '/api/close/sources',
    closePeriods: '/api/close/periods',
    closePeriod: (id) => `/api/close/periods/${id}`,
    closeRun: (id) => `/api/close/periods/${id}/run`,
    closeRunAsync: (id) => `/api/close/periods/${id}/run-async`,
    closeRunState: (id) => `/api/close/runs/${id}`,
    closeApprove: (id) => `/api/close/periods/${id}/approve`,
    closeReopen: (id) => `/api/close/periods/${id}/reopen`,
    closeEvidence: (id) => `/api/close/periods/${id}/evidence`,
    closeException: (id) => `/api/close/exceptions/${id}`,
    closeVariance: (id) => `/api/close/variances/${id}`,
    closeInput: (id, kind) => `/api/close/periods/${id}/inputs/${kind}`,
    closeBudgetTemplate: (id) => `/api/close/periods/${id}/inputs/budget/template`,
    closeLedgerFileCreate: '/api/close/ledgers/file',
    closeLedgerFiles: (id) => `/api/close/ledgers/${id}/files`,
    closeLedgerUpload: (id, kind) => `/api/close/ledgers/${id}/files/${kind}`,
    closeLedgerFileDelete: (id, f) => `/api/close/ledgers/${id}/files/${f}`,
    closeLedgerTemplate: (kind) => `/api/close/ledgers/templates/${kind}`,
    closeNetsuite: '/api/close/ledgers/netsuite',
    closePolicy: '/api/close/policy',
  },
  apiFetch: jest.fn(),
  apiDownload: jest.fn(),
  apiUpload: jest.fn(),
}));

const VARIANCE = {
  id: 7, account_id: '2', account_name: 'Advertising', reporting_line: 'Operating expenses', section: 'Expenses',
  actual: 1800, budget: 400, prior: 400, variance: 1400, variance_pct: 3.5, favourable: false, material: true,
  explanation: 'AdCo spend of $1,500.00 drove the variance.', nature: 'one-off', explained_by: 'ai',
  evidence: {
    postings: [{ txn_id: '102', date: '2026-10-10', type: 'Expense', counterparty: 'AdCo', memo: null, amount: 1500 }],
    postings_total: 2, drivers: [{ counterparty: 'AdCo', this_month: 1500, prior_month: 400, change: 1100, postings: 1, txn_ids: ['102'] }],
    cited_txn_ids: ['102'], threshold: 500,
  },
  owner_comment: null, status: 'draft', approved_by: null, approved_at: null,
};

function state(overrides = {}) {
  return {
    period: { id: 1, month: '2026-10', status: 'open', materiality_abs: 500, materiality_pct: 0.1, data_source: { id: 4, name: 'QuickBooks Online', kind: 'quickbooks' } },
    run: { id: 3, status: 'succeeded', error: null, finished_at: '2026-11-18T10:00:00Z', snapshot_hash: 'abc123', by: 'Investor' },
    last_good_run_id: 3,
    inputs: { budget: { label: 'Demo budget (generated)', generated: true, basis: 'Generated.' }, bank: { label: 'Demo bank statement (generated)', generated: true, notes: [] } },
    mapping: { version: 'v1', label: 'v1 · generated', accounts: 3 },
    tie_outs: [{ id: 'tb_balances', name: 'Trial balance balances', status: 'pass', expected: 1, actual: 1, difference: 0, detail: 'ok', sources: ['Trial balance'], breaks: [] }],
    bank: { account_name: 'Checking', book_balance: 100, bank_balance: 100, outstanding_total: 0, not_in_books_total: 0, adjusted_book_balance: 100, unexplained_difference: 0, reconciled: true, matched: [], unmatched_ledger: [], unmatched_bank: [], match_rule: 'Same amount' },
    exceptions: [],
    variances: [VARIANCE],
    steps: [{ id: 'collect', name: 'Collect', state: 'done', detail: '8 GL postings', meta: '' }],
    blockers: ['1 material variance not yet approved.'],
    activity: [],
    ...overrides,
  };
}

beforeEach(() => { apiFetch.mockReset(); apiUpload.mockReset(); });

test('offers three ways to bring a ledger in when there is none', async () => {
  apiFetch.mockResolvedValueOnce([]);
  const onOpenConnectors = jest.fn();
  render(<CloseWorkspace onOpenConnectors={onOpenConnectors} />);
  fireEvent.click(await screen.findByRole('button', { name: /Connect QuickBooks Online/ }));
  expect(onOpenConnectors).toHaveBeenCalled();
  expect(screen.getByRole('button', { name: /Connect NetSuite/ })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Upload ledger exports/ })).toBeInTheDocument();
});

test('creates a ledger from uploaded files and opens it', async () => {
  apiFetch
    .mockResolvedValueOnce([])  // no ledgers yet
    .mockResolvedValueOnce({ id: 9, name: 'Acme exports', kind: 'ledger_file', files: [], trial_balance_months: [], gl_months: [] })
    .mockResolvedValueOnce([{ id: 9, name: 'Acme exports', kind: 'ledger_file' }])
    .mockResolvedValueOnce(state({ last_good_run_id: null, run: null, period: { ...state().period, data_source: { id: 9, name: 'Acme exports', kind: 'ledger_file' } } }))
    .mockResolvedValue({ id: 9, name: 'Acme exports', kind: 'ledger_file', files: [], trial_balance_months: [], gl_months: [] });
  render(<CloseWorkspace />);
  fireEvent.click(await screen.findByRole('button', { name: /Upload ledger exports/ }));
  fireEvent.change(screen.getByLabelText('Company or ledger name'), { target: { value: 'Acme exports' } });
  fireEvent.click(screen.getByRole('button', { name: 'Create and upload files' }));
  await waitFor(() => expect(apiFetch).toHaveBeenCalledWith('/api/close/ledgers/file', { method: 'POST', body: { name: 'Acme exports' } }));
  expect(await screen.findByRole('region', { name: /Ledger files/ })).toBeInTheDocument();
  expect(screen.getByText(/To close October 2026, upload GL detail/)).toBeInTheDocument();
});

test('ledger files say when account types were guessed and offer the chart of accounts', async () => {
  apiFetch.mockResolvedValueOnce({
    id: 9, name: 'Acme (QuickBooks)', kind: 'ledger_file', has_chart: false, type_sources: { guessed: 15 },
    trial_balance_months: ['2026-10'], gl_months: ['2026-10'],
    files: [{ id: 1, kind: 'trial_balance', month: '2026-10', filename: 'Trial Balance.csv', rows: 15, uploaded_at: null }],
  });
  render(<LedgerFilesPanel sourceId={9} month="2026-10" editable />);
  expect(await screen.findByText(/type of 15 accounts was guessed/)).toHaveTextContent('Upload your chart of accounts');
  fireEvent.click(screen.getByRole('button', { name: 'Upload chart of accounts' }));
  expect(screen.getByRole('dialog', { name: /Upload chart of accounts/ })).toBeInTheDocument();
  expect(screen.queryByLabelText(/Trial balance at the end of/)).not.toBeInTheDocument();
});

test('the person who ran the close cannot approve it, and sees why', async () => {
  const blocked = 'You ran this close, so someone else has to approve it (separation of duties). Ask a colleague to review and approve.';
  apiFetch
    .mockResolvedValueOnce([{ id: 4, name: 'QuickBooks Online', kind: 'quickbooks' }])
    .mockResolvedValueOnce(state({
      blockers: [blocked], viewer: { id: 1, role: 'member', prepared_this_close: true, approval_blocked: blocked },
      policy: { require_separate_approver: true },
    }));
  render(<CloseWorkspace />);
  expect(await screen.findByText(/so a colleague approves it/)).toBeInTheDocument();
  const approve = screen.getByRole('button', { name: 'Approve' });
  expect(approve).toBeDisabled();
  expect(approve).toHaveAttribute('title', blocked);
  expect(screen.queryByText(/One-person finance team/)).not.toBeInTheDocument();  // members can't switch it off
});

test("shows the side-by-side comparison with the team's signed-off close", async () => {
  apiFetch
    .mockResolvedValueOnce([{ id: 4, name: 'QuickBooks Online', kind: 'quickbooks' }])
    .mockResolvedValueOnce(state({
      comparison: {
        label: 'Signed-off close: october.xlsx',
        summary: { compared: 2, agree: 1, differ: 1, material: 1, material_without_team_comment: 0, team_unmatched_rows: 0 },
        rows: [
          { account_id: '2', account_name: 'Advertising', sidwell_actual: 1800, team_actual: 1700, difference: 100, status: 'differs',
            material: true, sidwell_explanation: 'AdCo spend drove it.', team_comment: 'Search campaign' },
          { account_id: '1', account_name: 'Sales', sidwell_actual: 5000, team_actual: 5000, difference: 0, status: 'agrees',
            material: false, sidwell_explanation: null, team_comment: 'Acme' },
        ],
      },
    }));
  render(<CloseWorkspace />);
  fireEvent.click(await screen.findByRole('tab', { name: /Side by side/ }));
  expect(screen.getByText(/1 of 2 accounts agree/)).toBeInTheDocument();
  expect(screen.getByText('Differs')).toBeInTheDocument();
  expect(screen.getByText('Search campaign')).toBeInTheDocument();
});

test('shows the run, opens a cell source with cited postings, and approves a line', async () => {
  apiFetch.mockImplementation(async (url, opts = {}) => {
    if (url === '/api/close/sources') return [{ id: 4, name: 'QuickBooks Online', kind: 'quickbooks' }];
    if (url === '/api/close/periods') return state();
    if (url === '/api/close/variances/7') return { ...VARIANCE, status: 'approved' };
    if (url === '/api/close/periods/1') return state({ variances: [{ ...VARIANCE, status: 'approved' }], blockers: [] });
    throw new Error(`unexpected ${opts.method || 'GET'} ${url}`);
  });
  render(<CloseWorkspace />);

  expect(await screen.findByText('Advertising')).toBeInTheDocument();
  expect(screen.getByText(/Before you can approve/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Approve close' })).toBeDisabled();

  fireEvent.click(screen.getByRole('button', { name: /Advertising explanation, show source/ }));
  const panel = screen.getByRole('complementary', { name: 'Source' });
  expect(within(panel).getByText(/Written by AI/)).toBeInTheDocument();
  expect(within(panel).getByText('Cited')).toBeInTheDocument();
  expect(within(panel).getByText(/AdCo: \$1,500.00 this month/)).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await waitFor(() => expect(apiFetch).toHaveBeenCalledWith('/api/close/variances/7', { method: 'PATCH', body: { status: 'approved' } }));
  expect(await screen.findByRole('button', { name: 'Approve close' })).toBeEnabled();
});

test('explains what a run does before the first run', async () => {
  apiFetch.mockImplementation(async (url) => {
    if (url === '/api/close/sources') return [{ id: 4, name: 'QuickBooks Online', kind: 'quickbooks' }];
    return state({ run: null, last_good_run_id: null, steps: [], variances: [], blockers: ['Run the close first.'] });
  });
  render(<CloseWorkspace />);
  expect(await screen.findByText(/What "Run close" does/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Run close' })).toBeEnabled();
});

test('workflow library opens available workflows only', () => {
  const onOpen = jest.fn();
  render(<WorkflowLibrary onOpenWorkflow={onOpen} />);
  fireEvent.click(screen.getAllByRole('button', { name: 'Open' })[0]);
  expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: 'month-end-close' }));
  screen.getAllByRole('button', { name: 'Soon' }).forEach((b) => expect(b).toBeDisabled());
});

test('home shows why current tools fall short', () => {
  render(<SuggestedPrompts onSelectPrompt={() => {}} onOpenWorkflow={() => {}} onBrowseWorkflows={() => {}} />);
  expect(screen.getByText("Why current tools don't fix it")).toBeInTheDocument();
  expect(screen.getByText(/finance can't sign a number nobody can prove/)).toBeInTheDocument();
});


test('uploads a bank statement: previews it, then uses it and re-runs the close', async () => {
  const uploaded = {
    ...state().inputs,
    bank: { label: 'Bank statement: chase.csv', generated: false, account_name: 'Checking', closing_balance: 12485,
      notes: ['Uploaded from chase.csv.'], source: { filename: 'chase.csv', uploaded_by: 'Priya', uploaded_at: '2026-11-19T09:00:00Z' } },
  };
  apiFetch
    .mockResolvedValueOnce([{ id: 4, name: 'QuickBooks Online' }])
    .mockResolvedValueOnce(state())
    // The re-run goes through the background endpoint now: start it, poll it
    // once, then re-read the period for the new numbers.
    .mockResolvedValueOnce({ run_id: 11, status: 'running', progress: [], phases: [] })
    .mockResolvedValueOnce({ run_id: 11, status: 'succeeded', progress: [], phases: [] })
    .mockResolvedValueOnce(state({ inputs: uploaded }));
  apiUpload
    .mockResolvedValueOnce({ saved: false, preview: {
      ok: true, filename: 'chase.csv', header_row: 4, columns: ['Date', 'Description', 'Withdrawals', 'Deposits', 'Balance'],
      mapping: { date: 'Date', description: 'Description', amount: null, debit: 'Withdrawals', credit: 'Deposits', balance: 'Balance', invert: false },
      accounts: [{ id: '9', name: 'Checking', book_balance: 12200 }], account_id: '9', book_balance: 12200, needs: [],
      issues: [{ level: 'warning', message: '1 transaction outside October 2026 was left out.' }],
      summary: { lines: 4, deposits: 5000, withdrawals: -2515, first_date: '2026-10-03', last_date: '2026-10-31', opening_balance: 10000, closing_balance: 12485, balance_from: 'file' },
      sample: [{ id: 'B0001', date: '2026-10-03', description: 'LANDLORD RENT', amount: -1000 }], unmatched: [],
    } })
    .mockResolvedValueOnce({ saved: true, state: state({ inputs: uploaded }) });

  render(<CloseWorkspace />);
  const inputs = await screen.findByRole('region', { name: /Inputs/ });
  expect(within(inputs).getAllByText('Demo (generated)')).toHaveLength(2);
  fireEvent.click(within(inputs).getByRole('button', { name: 'Upload bank statement' }));

  const dialog = screen.getByRole('dialog');
  const file = new File(['Date,Description'], 'chase.csv', { type: 'text/csv' });
  fireEvent.change(within(dialog).getByLabelText('Choose a file'), { target: { files: [file] } });
  expect(await within(dialog).findByText('1 transaction outside October 2026 was left out.')).toBeInTheDocument();
  expect(within(dialog).getByLabelText('Money out')).toHaveValue('Withdrawals');
  expect(apiUpload.mock.calls[0][1].get('save')).toBe('false');

  fireEvent.click(within(dialog).getByRole('button', { name: 'Use this file' }));
  await waitFor(() => expect(apiFetch).toHaveBeenCalledWith('/api/close/periods/1/run-async', { method: 'POST' }));
  expect(apiUpload.mock.calls[1][1].get('save')).toBe('true');
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(await screen.findByText('Your file')).toBeInTheDocument();
});
