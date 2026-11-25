// The workflow library. Only "available" workflows open; the rest show what's
// coming. Month-end close is the proof of concept in v1/PROBLEM.md.

// status: available | soon
export const WORKFLOWS = [
  {
    id: 'month-end-close',
    title: 'Month-end close',
    when: 'Days 1–8',
    description: 'Pull the month from your ledger, match the bank, tie everything out, explain material variances from the actual postings, and approve.',
    output: 'Reconciliation, variances, evidence pack',
    steps: 5,
    status: 'available',
  },
  {
    id: 'flash',
    title: 'Flash read',
    when: 'Days 2–3',
    description: 'Run the close on soft-close numbers, marked provisional, so big movers surface before the books are final.',
    output: 'Provisional review',
    steps: 4,
    status: 'soon',
  },
  {
    id: 'late-change',
    title: 'Late change re-run',
    when: 'Any time',
    description: 'When a closed period changes, find what moved, re-run only the affected lines and notify reviewers.',
    output: 'Change log',
    steps: 4,
    status: 'soon',
  },
  {
    id: 'accruals',
    title: 'Accrual review',
    when: 'Days 1–3',
    description: 'Check accrual estimates against invoices received after period end and flag the ones to true up.',
    output: 'Accrual list',
    steps: 3,
    status: 'soon',
  },
  {
    id: 'board-pack',
    title: 'Board pack draft',
    when: 'Quarterly',
    description: 'Roll approved monthly commentary into a quarterly board narrative for CFO and CEO review.',
    output: 'Board pack draft',
    steps: 5,
    status: 'soon',
  },
];
