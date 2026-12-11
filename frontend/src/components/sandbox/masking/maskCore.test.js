import * as XLSX from 'xlsx';
import {
  buildMapping, findHeader, headersOf, isMasked, makeUnmask, maskText, nameRegex, compilePatterns, toCsv,
} from './maskCore';
import { readGrid, runMaskJob } from './maskJob';

const fs = require('fs');
const path = require('path');
const nodeCrypto = require('crypto');

const FIX = path.join(__dirname, '__fixtures__');
const rules = JSON.parse(fs.readFileSync(path.join(FIX, 'rules.json'), 'utf8'));
const expected = JSON.parse(fs.readFileSync(path.join(FIX, 'expected.json'), 'utf8'));
const glText = fs.readFileSync(path.join(FIX, 'sample_gl.csv'), 'utf8');
const bankText = fs.readFileSync(path.join(FIX, 'sample_bank.csv'), 'utf8');
const sha256 = async (b) => nodeCrypto.createHash('sha256').update(Buffer.from(b)).digest('hex');
const fileOf = (text, name) => {
  const buf = Buffer.from(text, 'utf8');
  return { name, arrayBuffer: async () => buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) };
};
const parseCsv = (csv) => XLSX.utils.sheet_to_json(XLSX.read(csv, { type: 'string', raw: true }).Sheets.Sheet1,
  { header: 1, raw: false, defval: '' });

describe('browser masking matches the server (shared fixture from backend/scripts/build_masking_fixture.py)', () => {
  test('gives every name the same token the server would', async () => {
    const out = await runMaskJob({ files: [{ key: 'g', kind: 'gl', file: fileOf(glText, 'gl.csv') }], rules }, { sha256 });
    expect(out.errors).toEqual([]);
    expect(out.mapping).toEqual(expected.mapping);
  });

  test.each([
    ['gl', [], 'gl'], ['gl', ['Memo'], 'gl_sensitive'], ['bank', [], 'bank'], ['bank', ['Description'], 'bank_sensitive'],
  ])('masks the %s file cell for cell (sensitive: %j)', async (kind, sensitive, key) => {
    const files = [{ key: 'g', kind: 'gl', file: fileOf(glText, 'gl.csv') }];
    if (kind === 'bank') files.push({ key: 'b', kind: 'bank', file: fileOf(bankText, 'bank.csv') });
    const out = await runMaskJob({ files, rules, sensitive: { [kind === 'gl' ? 'g' : 'b']: sensitive } }, { sha256 });
    expect(out.errors).toEqual([]);
    const res = out.results.find((r) => r.kind === kind);
    const rows = parseCsv(res.csv);
    expect(rows).toEqual(expected.masked[key].rows);
    expect(res.counts).toEqual(expected.masked[key].counts);
  });

  test('no real name is left anywhere in what would be uploaded', async () => {
    const files = [{ key: 'g', kind: 'gl', file: fileOf(glText, 'gl.csv') }, { key: 'b', kind: 'bank', file: fileOf(bankText, 'bank.csv') }];
    const out = await runMaskJob({ files, rules }, { sha256 });
    const uploaded = out.results.map((r) => r.csv).join('\n');
    Object.keys(out.mapping).filter((n) => n.length >= 4).forEach((name) => {
      expect(uploaded.toLowerCase()).not.toContain(name.toLowerCase());
    });
    expect(uploaded).not.toMatch(/@example\.com/);
    // ...and the hashes describe both the original and the masked bytes.
    const g = out.results.find((r) => r.kind === 'gl');
    expect(g.originalSha256).toBe(await sha256(Buffer.from(glText, 'utf8')));
    expect(g.maskedSha256).toBe(await sha256(new TextEncoder().encode(g.csv)));
  });
});

describe('failures block the upload', () => {
  test('a ledger with no name column is refused, not uploaded unmasked', async () => {
    const csv = 'Date,Account,Debit,Credit,Memo\n2026-11-01,Sales,,100,Paid by Acme Pty\n';
    const out = await runMaskJob({ files: [{ key: 'g', kind: 'gl', file: fileOf(csv, 'gl.csv') }], rules }, { sha256 });
    expect(out.results).toEqual([]);
    expect(out.errors[0].message).toMatch(/No customer\/supplier name column/);
  });

  test('an unreadable file is an error, not a pass-through', async () => {
    const out = await runMaskJob({ files: [{ key: 'g', kind: 'gl', file: fileOf('x', 'gl.pdf') }], rules }, { sha256 });
    expect(out.results).toEqual([]);
    expect(out.errors[0].message).toMatch(/\.csv or \.xlsx/);
  });
});

describe('pieces', () => {
  test('finds the header below title rows', () => {
    const grid = [['Coastal Range', ''], ['General ledger', ''], ['', ''], ['Date', 'Account', 'Amount'], ['2026-11-01', 'Sales', '10']];
    expect(findHeader(grid, rules.columns.gl.keywords)).toBe(3);
    expect(headersOf(['Name', '', 'Name'])).toEqual(['Name', 'Column 2', 'Name (2)']);
  });

  test('server patterns compile and mask in JS', () => {
    const counts = {};
    const out = maskText('Call 0412 555 019 or mail a.b@example.com, ABN 51 824 753 556', new Map(), null,
      compilePatterns(rules), counts);
    expect(out).not.toMatch(/0412|example|824/);
    expect(counts.emails).toBe(1);
  });

  test('names are masked inside memos, as whole words, any case', () => {
    const map = { 'Acme Pty': 'Supplier 001' };
    const lookup = new Map([['acme pty', 'Supplier 001']]);
    const counts = {};
    expect(maskText('Paid ACME PTY for stock; Acme Pty Ltd too; Acme Ptyx not', lookup, nameRegex(Object.keys(map)), [], counts))
      .toBe('Paid Supplier 001 for stock; Supplier 001 Ltd too; Acme Ptyx not');
  });

  test('later files keep earlier tokens and continue the numbering', () => {
    const first = buildMapping([{ counterparty: 'Beta', txnType: 'Bill' }], rules);
    const next = buildMapping([{ counterparty: 'Alpha', txnType: 'Bill' }, { counterparty: 'Beta', txnType: 'Bill' }], rules, first);
    expect(next).toEqual({ Beta: 'Supplier 001', Alpha: 'Supplier 002' });
  });

  test('tokens and generic words count as masked; names do not', () => {
    expect(isMasked('Customer 014', rules)).toBe(true);
    expect(isMasked('Payroll', rules)).toBe(true);
    expect(isMasked('Acme Pty', rules)).toBe(false);
  });

  test('unmask puts real names back on screen only', () => {
    const unmask = makeUnmask({ 'Acme Pty': 'Supplier 001' });
    expect(unmask('Supplier 001: invoiced twice; Supplier 0011 untouched')).toBe('Acme Pty: invoiced twice; Supplier 0011 untouched');
    expect(makeUnmask({})('Supplier 001')).toBe('Supplier 001');
  });

  test('csv output quotes what needs quoting', () => {
    expect(toCsv([['a,b', 'say "hi"', ' x', 'plain']])).toBe('"a,b","say ""hi"""," x",plain');
  });

  test('reads Excel dates and numbers exactly', () => {
    const ws = XLSX.utils.aoa_to_sheet([['Date', 'Name', 'Amount'], [new Date(2026, 10, 4), 'Acme', 1234.56]], { cellDates: true });
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, ws, 'GL');
    const buf = XLSX.write(wb, { type: 'array', bookType: 'xlsx' });
    expect(readGrid(buf, 'gl.xlsx')).toEqual([['Date', 'Name', 'Amount'], ['2026-11-04', 'Acme', '1234.56']]);
  });
});
