// What each sandbox upload needs. Mirrors backend/app/sandbox/ingest.py: the
// "also accepted" names are the headings the reader recognises, so keep the
// two in step if the reader's column matching changes.

const MONTH_ABBR = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export function quarterMonths(quarter) {
  const m = /^(\d{4})-Q([1-4])$/.exec(quarter || '');
  if (!m) return ['Oct 2026', 'Nov 2026', 'Dec 2026'];
  const year = m[1];
  const first = 3 * Number(m[2]) - 3;
  return [0, 1, 2].map((i) => `${MONTH_ABBR[first + i]} ${year}`);
}

function quarterDate(quarter, monthIndex, day) {
  const m = /^(\d{4})-Q([1-4])$/.exec(quarter || '') || [null, '2026', '4'];
  const month = 3 * Number(m[2]) - 2 + monthIndex;
  return `${String(day).padStart(2, '0')}/${String(month).padStart(2, '0')}/${m[1]}`;
}

export const FORMATS = {
  gl: {
    summary: 'One row per posting line for the whole quarter, as exported from your ledger.',
    columns: [
      { name: 'Date', required: true, aka: 'Transaction date, Posting date', note: 'Day first (31/10/2026) or ISO (2026-10-31).' },
      { name: 'Account Name', required: 'or', aka: 'Account, GL account', note: 'Account Name or Account Code is needed; both is best.' },
      { name: 'Account Code', required: 'or', aka: 'Account number, GL code', note: 'Codes starting 4 are read as income, 5 cost of sales, 6–7 expenses.' },
      { name: 'Debit', required: 'or', aka: 'Dr', note: 'Debit and Credit columns, or one signed Amount column.' },
      { name: 'Credit', required: 'or', aka: 'Cr' },
      { name: 'Amount', required: 'or', note: 'Only if there are no Debit/Credit columns. Positive = debit, negative = credit.' },
      { name: 'Account Type', aka: 'Type', note: 'Income, Cost of Sales, Expense, Bank, Accounts Payable… Without it, types are guessed.' },
      { name: 'Entity', aka: 'Subsidiary, Company', note: 'Leave out for a single company.' },
      { name: 'Counterparty', aka: 'Name, Customer, Supplier, Vendor', note: 'Needed for the duplicate-invoice and missing-bill checks.' },
      { name: 'Doc Number', aka: 'Number, Reference', note: 'Invoice or bill number.' },
      { name: 'Txn Type', aka: 'Transaction type', note: 'Invoice, Bill, Receipt…' },
      { name: 'Memo', aka: 'Description, Narration' },
    ],
    example: (q) => [
      ['Date', 'Entity', 'Account Code', 'Account Name', 'Account Type', 'Txn Type', 'Doc Number', 'Counterparty', 'Memo', 'Debit', 'Credit'],
      [quarterDate(q, 0, 13), 'Company', '1200', 'Accounts Receivable', 'Accounts Receivable', 'Invoice', 'INV-1001', 'Customer A', 'Goods sold', '5500.00', ''],
      [quarterDate(q, 0, 13), 'Company', '4000', 'Sales', 'Income', 'Invoice', 'INV-1001', 'Customer A', 'Goods sold', '', '5500.00'],
      [quarterDate(q, 0, 20), 'Company', '6100', 'Rent', 'Expense', 'Bill', 'BILL-2001', 'Landlord Pty Ltd', 'Office rent', '3000.00', ''],
      [quarterDate(q, 0, 20), 'Company', '2000', 'Accounts Payable', 'Accounts Payable', 'Bill', 'BILL-2001', 'Landlord Pty Ltd', 'Office rent', '', '3000.00'],
    ],
  },
  reported: {
    summary: 'The figures you already reported, one row per month (and per entity if you have several).',
    columns: [
      { name: 'Month', required: true, aka: 'Period', note: 'One of the quarter\'s months, e.g. "Oct 2026".' },
      { name: 'Revenue', required: 'or', aka: 'Sales, Turnover', note: 'At least one figure column is needed. Missing figures are simply not compared.' },
      { name: 'COGS', aka: 'Cost of sales, Direct costs' },
      { name: 'Gross margin', aka: 'Gross profit' },
      { name: 'Operating expenses', aka: 'Opex, Overheads' },
      { name: 'Net profit', aka: 'Net income' },
      { name: 'Closing cash', aka: 'Cash, Bank balance' },
      { name: 'Entity', aka: 'Subsidiary, Company', note: 'Leave out for a single company. A row named "Total" or "Group" is read as the group figure.' },
    ],
    example: (q) => {
      const ms = quarterMonths(q);
      return [
        ['Entity', 'Month', 'Revenue', 'COGS', 'Gross margin', 'Operating expenses', 'Net profit', 'Closing cash'],
        ['Company', ms[0], '210000.00', '98000.00', '112000.00', '85000.00', '27000.00', '225000.00'],
        ['Company', ms[1], '205000.00', '96000.00', '109000.00', '84000.00', '25000.00', '238000.00'],
        ['Company', ms[2], '230000.00', '101000.00', '129000.00', '86000.00', '43000.00', '262000.00'],
      ];
    },
  },
  bank: {
    summary: 'Your bank statement lines for the quarter.',
    columns: [
      { name: 'Date', required: true, aka: 'Transaction date', note: 'Day first or ISO, like the ledger.' },
      { name: 'Debit', required: 'or', aka: 'Withdrawal, Money out', note: 'Debit and Credit columns, or one signed Amount column.' },
      { name: 'Credit', required: 'or', aka: 'Deposit, Money in' },
      { name: 'Amount', required: 'or', note: 'Only if there are no Debit/Credit columns. Money in positive, money out negative.' },
      { name: 'Description', aka: 'Narrative, Details, Memo' },
      { name: 'Balance', aka: 'Running balance', note: 'Optional, but needed to check the closing balance.' },
      { name: 'Entity', aka: 'Subsidiary, Company', note: 'Leave out for a single company.' },
    ],
    example: (q) => [
      ['Date', 'Entity', 'Description', 'Debit', 'Credit', 'Balance'],
      [quarterDate(q, 0, 13), 'Company', 'OPENING BALANCE', '', '', '240000.00'],
      [quarterDate(q, 0, 15), 'Company', 'DEPOSIT CUSTOMER A', '', '5500.00', '245500.00'],
      [quarterDate(q, 0, 21), 'Company', 'PAYMENT TO LANDLORD PTY LTD', '3000.00', '', '242500.00'],
    ],
  },
  budget: {
    summary: 'One row per account, with a column for each month of the quarter.',
    columns: [
      { name: 'Account Name', required: 'or', aka: 'Account, Line item, Category', note: 'Account Name or Account Code; use the same names or codes as the ledger.' },
      { name: 'Account Code', required: 'or', aka: 'GL code' },
      { name: 'One column per month', required: true, note: 'Headed with the month, e.g. "Oct 2026". Or use a Month column plus an Amount (or Budget) column.' },
      { name: 'Entity', aka: 'Subsidiary, Company', note: 'Leave out for a single company.' },
    ],
    example: (q) => {
      const ms = quarterMonths(q);
      return [
        ['Entity', 'Account Code', 'Account Name', ...ms],
        ['Company', '4000', 'Sales', '200000', '205000', '225000'],
        ['Company', '5000', 'Cost of goods sold', '95000', '96000', '100000'],
        ['Company', '6100', 'Rent', '3000', '3000', '3000'],
      ];
    },
  },
};

export const GENERAL_RULES = [
  'CSV (UTF-8) or Excel .xlsx, up to 10 MB each.',
  'Column headings in one row above the data. Title rows above the headings are fine.',
  'Amounts as plain numbers: 1,234.50, (1,234.50) and A$ signs are all read.',
];

function csvCell(v) {
  return /[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v;
}

export function downloadTemplate(kind, quarter) {
  const rows = FORMATS[kind].example(quarter);
  const csv = rows.map((r) => r.map(csvCell).join(',')).join('\r\n') + '\r\n';
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = `sidwell-template-${kind}-${quarter || 'quarter'}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
