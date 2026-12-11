// Read and mask a batch of files. Runs inside the Web Worker (maskWorker.js),
// so a large export doesn't freeze the page. Nothing here talks to the
// network: the masked CSV goes back to the page, which uploads it.
import * as XLSX from 'xlsx';
import {
  buildMapping, findHeader, guessColumns, headersOf, ledgerParties, maskGrid, textColumns, toCsv,
  unmaskedCounterparties,
} from './maskCore';

const KEYWORDS = { budget: ['account', 'budget', 'entity', 'code'], reported: ['revenue', 'month', 'profit', 'entity', 'cash'] };
const pad = (n) => String(n).padStart(2, '0');

function readBuffer(file) {
  if (file.arrayBuffer) return file.arrayBuffer();
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result);
    r.onerror = () => reject(r.error || new Error('The file could not be read.'));
    r.readAsArrayBuffer(file);
  });
}

function decodeText(buf) {
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(buf).replace(/^﻿/, '');
  } catch (e) {
    return new TextDecoder('windows-1252').decode(buf);
  }
}

function cellText(v) {
  if (v == null) return '';
  if (v instanceof Date) return `${v.getFullYear()}-${pad(v.getMonth() + 1)}-${pad(v.getDate())}`;
  if (typeof v === 'number') return Number.isFinite(v) ? String(v) : '';
  if (typeof v === 'boolean') return v ? 'TRUE' : 'FALSE';
  return String(v).trim();
}

/** Every row of the first sheet as strings, like the server's read_grid. */
export function readGrid(buf, filename) {
  if (!buf || !buf.byteLength) throw new Error('The file is empty.');
  const lower = (filename || '').toLowerCase();
  let wb;
  if (/\.(csv|txt)$/.test(lower)) {
    // Read as text, not values, so codes like 0412 keep their leading zero.
    wb = XLSX.read(decodeText(buf), { type: 'string', raw: true });
  } else if (/\.(xlsx|xlsm|xls)$/.test(lower)) {
    try {
      wb = XLSX.read(new Uint8Array(buf), { type: 'array', cellDates: true });
    } catch (e) {
      throw new Error('That Excel file couldn\'t be opened. Check it opens in Excel, or save it as CSV.');
    }
  } else {
    throw new Error('Upload a .csv or .xlsx file.');
  }
  const ws = wb.Sheets[wb.SheetNames[0]];
  if (!ws) throw new Error('The file has no sheets.');
  const rows = XLSX.utils.sheet_to_json(ws, { header: 1, raw: true, defval: '', blankrows: true });
  const grid = rows.map((r) => r.map(cellText));
  while (grid.length && !grid[grid.length - 1].some((c) => c)) grid.pop();
  if (!grid.length) throw new Error('The file is empty.');
  const width = Math.max(...grid.map((r) => r.length));
  return grid.map((r) => (r.length < width ? [...r, ...Array(width - r.length).fill('')] : r));
}

function parse(kind, buf, filename, rules) {
  const grid = readGrid(buf, filename);
  const hints = rules.columns[kind];
  const headerIdx = findHeader(grid, hints ? hints.keywords : KEYWORDS[kind]);
  const headers = headersOf(grid[headerIdx]);
  const cols = hints ? guessColumns(headers, hints) : {};
  if (grid.length <= headerIdx + 1) throw new Error('Found a header row but no data under it.');
  return { grid, headerIdx, headers, cols };
}

async function defaultSha256(bytes) {
  const d = await crypto.subtle.digest('SHA-256', bytes);
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

const csvName = (name) => `${name.replace(/\.[^.]+$/, '')}.csv`;

/**
 * msg: { files: [{key, kind, file}], rules, existingMapping, sensitive: {key: [header]} }
 * Returns { mapping, results: [...], errors: [{key, filename, message}] }.
 * The mapping (real name -> token) is returned to the page, which keeps it
 * in memory; it is never uploaded.
 */
export async function runMaskJob(msg, { sha256 = defaultSha256 } = {}) {
  const { files, rules, existingMapping = {}, sensitive = {} } = msg;
  const parsed = [];
  const errors = [];
  for (const f of files) {
    try {
      const buf = await readBuffer(f.file);
      parsed.push({ ...f, buf, ...parse(f.kind, buf, f.file.name, rules) });
    } catch (e) {
      errors.push({ key: f.key, filename: f.file.name, message: e.message || String(e) });
    }
  }
  const ledgers = parsed.filter((p) => p.kind === 'gl');
  ledgers.forEach((p) => {
    if (!p.cols.counterparty) {
      errors.push({
        key: p.key, filename: p.file.name,
        message: 'No customer/supplier name column was found, so names can\'t be masked reliably. Name that column '
          + '"Name", "Customer", "Supplier" or "Counterparty" and try again.',
      });
    }
  });
  const parties = ledgers.flatMap((p) => ledgerParties(p.grid, p.headerIdx, p.headers, p.cols));
  const mapping = buildMapping(parties, rules, existingMapping);

  const results = [];
  for (const p of parsed) {
    if (errors.some((e) => e.key === p.key)) continue;
    try {
      const masked = maskGrid({
        kind: p.kind, grid: p.grid, headerIdx: p.headerIdx, headers: p.headers, cols: p.cols, mapping, rules,
        sensitive: sensitive[p.key] || [],
      });
      const left = p.kind === 'gl'
        ? unmaskedCounterparties(masked.grid, p.headerIdx, p.headers, p.cols, rules) : [];
      if (left.length) throw new Error(`${left.length} names in the ledger couldn't be masked, so it won't be uploaded.`);
      const csv = toCsv(masked.grid);
      const bytes = new TextEncoder().encode(csv);
      results.push({
        key: p.key, kind: p.kind, filename: p.file.name, name: csvName(p.file.name), csv,
        counts: masked.counts, preview: masked.preview, changedRows: masked.changedRows,
        rows: p.grid.length - p.headerIdx - 1, headers: p.headers,
        textColumns: (p.kind === 'gl' || p.kind === 'bank') ? textColumns(p.kind, p.headers, p.cols) : [],
        counterpartyColumn: p.cols.counterparty || null,
        originalSha256: await sha256(new Uint8Array(p.buf)), maskedSha256: await sha256(bytes),
      });
    } catch (e) {
      errors.push({ key: p.key, filename: p.file.name, message: e.message || String(e) });
    }
  }
  return { mapping, results, errors };
}
