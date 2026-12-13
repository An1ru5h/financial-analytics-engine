import React from 'react';
import fs from 'fs';
import path from 'path';
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { ExceptionsStep, ExplainStep } from './ResultSteps';
import useMasking from './masking/useMasking';
import { apiFetch } from '../../config/api';

jest.mock('../../config/api', () => {
  const actual = jest.requireActual('../../config/api');
  return { ...actual, apiFetch: jest.fn() };
});

const rules = JSON.parse(fs.readFileSync(path.join(__dirname, 'masking', '__fixtures__', 'rules.json'), 'utf8'));

const flag = {
  id: 'B-Retail-T1', letter: 'B', rule: 'Duplicate invoice', rule_id: 'duplicate_invoice', entity: 'Retail',
  month: '2026-12', severity: 'issue', title: 'Supplier 001: invoice INV-9 posted twice', detail: 'Same amount and date.',
  amount: 1200, txn_ids: ['T1', 'T2'], bank_ids: [], why: { checks: ['Same invoice number'], settings: [] },
  action: null,
};

const variance = (over) => ({
  key: 'Retail|2026-12|6200', entity: 'Retail', month: '2026-12', section: 'Operating expenses', account: 'Marketing',
  actual: 4000, budget: 4100, var_budget: -100, material_budget: false, prior: 22200, var_prior: -18200,
  material_prior: true, signoff: { status: 'draft' },
  wording: { text: 'Marketing fell on November.', by: 'code', basis: 'Written by code' },
  comparison: 'actuals',
  drivers: [{ kind: 'counterparty', status: 'Confirmed', label: 'Supplier 001: A$4,000 in Dec vs A$22,200 in Nov',
    impact: -18200, reason: 'Confirmed from the ledger: 4 postings.', txn_ids: ['T1'] }],
  to_check: [{ kind: 'context', status: 'Needs checking', label: 'Last month included what your note describes: "Black Friday"',
    reason: 'Needs checking, not counted as a driver because this compares actuals with actuals: 2 lines share words.',
    txn_ids: ['T3', 'T4'] }],
  ...over,
});

const session = (variances) => ({
  id: 's1', source: 'sample', ai_enabled: false, rules: [],
  action_statuses: [{ id: 'open', label: 'Open' }, { id: 'investigating', label: 'Investigating' },
    { id: 'explained', label: 'Explained' }, { id: 'needs_adjustment', label: 'Needs adjustment' }],
  results: { exceptions: [flag], exception_counts: { by_rule: {} }, reconciliations: {}, variances },
});

test('against actuals the drivers carry no Likely tag and inferred items sit apart under Needs checking', () => {
  render(<ExplainStep session={session([variance()])} busy={false} onOpenSource={() => {}} onSignOff={() => {}}
    onAiPreview={() => {}} onAiToggle={() => {}} onNext={() => {}} />);
  expect(screen.getByText(/Compared with actuals/)).toBeInTheDocument();
  expect(screen.queryByText('Likely')).not.toBeInTheDocument();
  expect(screen.getAllByText('Needs checking').length).toBeGreaterThan(0);
  expect(screen.getByText(/Not drivers\./)).toBeInTheDocument();
});

test('against budget the Likely tag is still shown', () => {
  const v = variance({
    comparison: 'budget', material_budget: true, to_check: [],
    drivers: [{ kind: 'context', status: 'Likely', label: 'Matches your note', impact: 100, reason: 'Likely, not proven.', txn_ids: ['T1'] }],
  });
  render(<ExplainStep session={session([v])} busy={false} onOpenSource={() => {}} onSignOff={() => {}}
    onAiPreview={() => {}} onAiToggle={() => {}} onNext={() => {}} />);
  expect(screen.getByText('Likely')).toBeInTheDocument();
  expect(screen.getByText(/Compared with budget/)).toBeInTheDocument();
});

test('a reviewer records what they did about a flag', async () => {
  const onSetAction = jest.fn(async () => {});
  render(<ExceptionsStep session={session([])} busy={false} onOpenSource={() => {}} onEditRule={() => {}}
    onSetAction={onSetAction} onNext={() => {}} />);
  fireEvent.click(screen.getByText('Record what you did'));
  fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'needs_adjustment' } });
  fireEvent.change(screen.getByLabelText('Note'), { target: { value: 'Reverse the second posting' } });
  fireEvent.click(screen.getByText('Save to audit log'));
  await waitFor(() => expect(onSetAction).toHaveBeenCalledWith('flag', 'B-Retail-T1', 'needs_adjustment', 'Reverse the second posting'));
});

test('a note is masked in the browser before it is sent', async () => {
  apiFetch.mockImplementation(async (url) => {
    if (url.endsWith('/masking-rules')) return rules;
    throw new Error(`unexpected ${url}`);
  });
  const { result } = renderHook(() => useMasking());
  act(() => result.current.commit({ 'Harbour Freight Co': 'Supplier 004' }));
  const out = await result.current.maskNote('Called harbour freight co about the duplicate');
  expect(out).toBe('Called Supplier 004 about the duplicate');
  expect(out).not.toMatch(/harbour/i);
});
