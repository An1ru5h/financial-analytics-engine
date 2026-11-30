import { render, screen } from '@testing-library/react';
import ResultPanel from './ResultPanel';

const base = {
  columns: ['region', 'spend'],
  rows: [{ region: 'North', spend: 12000 }, { region: null, spend: 5000 }],
  total_rows: 2,
  log: ['Loaded GL as the primary source: 5 rows.'],
  joins: [{
    right: 'regions', right_label: 'Regions', left_on: ['cost_centre'], right_on: ['cost_centre'], how: 'left',
    matched_rows: 4, unmatched_primary_rows: 1, unmatched_primary_keys: [{ cost_centre: 'CC99' }],
    unmatched_other_rows: 0, unmatched_other_sample: [], duplicate_keys_on_other_side: 0, duplicate_key_sample: [],
  }],
  reconciliation: [{ stage: 'after joins', column: 'debit', expected: 33000, actual: 33000, difference: 0, status: 'ok', explanation: 'Primary total unchanged by the joins.' }],
  status: 'warn',
};

test('says unmatched rows are listed, not dropped, and shows the unmatched key', () => {
  render(<ResultPanel result={base} />);
  expect(screen.getByRole('status')).toHaveTextContent('1 rows had no match');
  expect(screen.getByText('CC99')).toBeInTheDocument();
});

test('a failed reconciliation says the totals do not tie and by how much', () => {
  const failed = {
    ...base,
    status: 'fail',
    reconciliation: [{ ...base.reconciliation[0], actual: 45000, difference: 12000, status: 'fail', explanation: 'Join duplicated rows.' }],
  };
  render(<ResultPanel result={failed} />);
  expect(screen.getByRole('status')).toHaveTextContent('Totals do not tie');
  expect(screen.getByRole('status')).toHaveTextContent('debit (after joins) is off by 12,000');
});
