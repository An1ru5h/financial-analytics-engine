import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import ConsolidationWorkspace from './ConsolidationWorkspace';
import { apiFetch } from '../../config/api';

jest.mock('../../config/api', () => {
  const u = (p) => () => p;
  return {
    API_ENDPOINTS: {
      consolidationGroups: '/groups',
      consolidationGroup: (id) => `/groups/${id}`,
      consolidationDemo: '/demo',
      consolidationRuns: (g, m) => `/groups/${g}/runs${m ? `?month=${m}` : ''}`,
      consolidationRun: (id) => `/runs/${id}`,
      consolidationAuditVerify: '/audit/verify',
      consolidationRates: u('/rates'),
      consolidationMappings: u('/m'), consolidationSuggest: u('/s'), consolidationApproveMappings: u('/a'),
      consolidationMapping: u('/mm'), consolidationElimination: u('/e'), consolidationApprove: u('/ap'),
      consolidationReopen: u('/r'), consolidationDrill: u('/d'), consolidationEvidence: u('/ev'),
    },
    apiFetch: jest.fn(),
    apiDownload: jest.fn(),
  };
});

const RUN = {
  id: 9, status: 'draft', presentation_currency: 'AUD', blockers: ['2 elimination entries still to approve or reject.'],
  warnings: [], summary: { entities: 4, ic_pairs: 6, ic_breaks: 1, ic_break_total: 5000, cta_total: -812.5 },
  translations: [{ code: 'AU01' }, { code: 'IN01' }],
  intercompany: [{ pair: 'AU01 ↔ IN01 (balance sheet)', a_translated: 30000, b_translated: -25000, difference: 5000,
    status: 'break', cause: 'in_transit', reason: 'In transit: INV-AU-1031 for 5,000.00 AUD on 2026-10-30 is in AU01\'s books only.' }],
  eliminations: [{ id: 1, description: 'Eliminate intercompany balances AU01 ↔ IN01', status: 'proposed',
    lines: [{ code: '1500', name: 'IC receivable', entity_code: 'AU01', debit: 0, credit: 30000 }] }],
  consolidated_tb: { out_of_balance: 0, rows: [{ code: '1000', name: 'Cash at bank', group_account_id: 1,
    by_entity: { AU01: 500000, IN01: 60000 }, eliminations_approved: 0, consolidated: 560000, pro_forma: 560000 }] },
};

test('shows intercompany breaks with their reason and the consolidated TB', async () => {
  apiFetch.mockImplementation(async (url) => {
    if (url === '/groups') return [{ id: 3, name: 'Acme Group (demo)', presentation_currency: 'AUD' }];
    if (url === '/groups/3') return { id: 3, name: 'Acme Group (demo)', presentation_currency: 'AUD', entities: [], accounts: [] };
    if (url.startsWith('/groups/3/runs')) return [{ id: 9, status: 'draft' }];
    if (url === '/runs/9') return RUN;
    if (url === '/audit/verify') return { ok: true, entries: 5 };
    throw new Error(`unexpected ${url}`);
  });
  render(<ConsolidationWorkspace />);
  expect(await screen.findByText(/INV-AU-1031/)).toBeInTheDocument();
  expect(screen.getByText('In transit')).toBeInTheDocument();
  expect(screen.getByText(/Audit chain verified/)).toBeInTheDocument();
  expect(screen.getAllByText('560,000.00')).toHaveLength(2); // consolidated and incl. proposed
  expect(screen.getByRole('button', { name: 'Approve consolidation' })).toBeDisabled();
});

test('an API error is shown on the page instead of crashing', async () => {
  apiFetch.mockRejectedValue(new Error('Upload the trial balance for IN01 first.'));
  render(<ConsolidationWorkspace />);
  await waitFor(() => expect(screen.getByText('Upload the trial balance for IN01 first.')).toBeInTheDocument());
});
