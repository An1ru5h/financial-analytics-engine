// Masking done in the browser before upload. Pure functions, no DOM, so the
// Web Worker and the tests share them.
//
// Ports of the server's rules, which arrive from GET /api/sandbox/masking-rules
// (backend app/sandbox/scrub.py and ingest.COLUMN_HINTS) so the two can't
// drift: find_header and _guess from app/close/uploads.py, the role and
// numbering of scrub.build_pseudonyms, and scrub.mask_text. The server checks
// the result and refuses a ledger whose counterparty column holds anything but
// tokens. backend/tests/premask.py is the Python mirror of this file.

export const HEADER_SCAN_ROWS = 30;
// Columns whose values are structure (dates, accounts, amounts) and are never
// rewritten; everything else is text that may hold a name.
const STRUCTURAL = {
  gl: ['date', 'entity', 'code', 'account', 'type', 'txn_type', 'doc', 'debit', 'credit', 'amount'],
  bank: ['date', 'entity', 'account', 'debit', 'credit', 'amount', 'balance'],
};
const PNL = { income: 'Revenue', other_income: 'Revenue', cogs: 'COGS', expense: 'Operating expenses', other_expense: 'Operating expenses' };

const MONEY = /^[\s(+-]*(?:[a-z]{1,3})?\s*[$€£¥₹]?\s*-?[\d][\d.,\s]*\)?\s*(?:cr|dr|-)?$/i;
export function looksLikeMoney(cell) {
  return MONEY.test(String(cell || '').trim());
}

/** Index of the header row (uploads.find_header). */
export function findHeader(grid, keywords) {
  let firstWide = null;
  for (let i = 0; i < Math.min(grid.length, HEADER_SCAN_ROWS); i += 1) {
    const filled = grid[i].filter((c) => c);
    if (filled.length < 2) continue;
    if (firstWide === null) firstWide = i;
    const named = filled.some((c) => keywords.some((k) => c.toLowerCase().includes(k)));
    if (named && !filled.some(looksLikeMoney)) return i;
  }
  return firstWide === null ? 0 : firstWide;
}

/** Header names, unique and never blank (uploads._headers). */
export function headersOf(row) {
  const seen = new Map();
  return row.map((h, i) => {
    const name = h || `Column ${i + 1}`;
    const n = (seen.get(name) || 0) + 1;
    seen.set(name, n);
    return n === 1 ? name : `${name} (${n})`;
  });
}

/** The first header matching the earliest pattern (uploads._guess). */
export function guess(headers, hint) {
  for (const p of hint.patterns) {
    const re = new RegExp(p);
    for (const h of headers) {
      const low = h.toLowerCase();
      if (hint.exclude.some((x) => new RegExp(x).test(low))) continue;
      if (re.test(low)) return h;
    }
  }
  return null;
}

export function guessColumns(headers, kindHints) {
  const out = {};
  Object.entries(kindHints.columns).forEach(([name, hint]) => { out[name] = guess(headers, hint); });
  return out;
}

/** ingest.normalise_type, for the Customer/Supplier role only. */
export function normaliseType(raw, code = '', name = '') {
  const t = (raw || '').toLowerCase();
  const n = (name || '').toLowerCase();
  if (t) {
    if (t.includes('bank') || t === 'cash') return 'bank';
    if (t.includes('receivable')) return 'receivable';
    if (t.includes('payable')) return 'payable';
    if (t.includes('cost of') || t.includes('cogs') || t.includes('direct cost')) return 'cogs';
    if (t.includes('other income')) return 'other_income';
    if (t.includes('income') || t.includes('revenue') || t.includes('sales')) return 'income';
    if (t.includes('other expense')) return 'other_expense';
    if (t.includes('expense')) return 'expense';
    if (t.includes('equity')) return 'equity';
    if (t.includes('liabilit')) return 'liability';
    if (t.includes('asset') || t.includes('inventory')) return 'asset';
  }
  if (/\b(bank|cash at|cheque|operating account)\b/.test(n)) return 'bank';
  const digit = (code || '').trim().slice(0, 1);
  return { 1: 'asset', 2: 'liability', 3: 'equity', 4: 'income', 5: 'cogs', 6: 'expense', 7: 'expense', 8: 'other_income', 9: 'other_expense' }[digit] || 'expense';
}

function roleOf(txnType, section, rules) {
  const t = (txnType || '').toLowerCase();
  if (rules.customer_types.includes(t) || section === 'Revenue') return 'Customer';
  if (rules.supplier_types.includes(t) || section === 'COGS' || section === 'Operating expenses') return 'Supplier';
  return 'Party';
}

/** {counterparty, txnType, section} for every ledger row, for buildMapping. */
export function ledgerParties(grid, headerIdx, headers, cols) {
  const at = (row, col) => (col ? String(row[headers.indexOf(col)] ?? '').trim() : '');
  return grid.slice(headerIdx + 1).map((row) => {
    const code = at(row, cols.code);
    const name = cols.account ? at(row, cols.account) : code;
    const atype = normaliseType(at(row, cols.type), code, name);
    return { counterparty: at(row, cols.counterparty), txnType: at(row, cols.txn_type), section: PNL[atype] || null };
  });
}

const pad3 = (n) => String(n).padStart(3, '0');

/**
 * Real name -> token, numbered by sorted name per role, as
 * scrub.build_pseudonyms does. With `existing`, names already mapped keep
 * their token and new names continue each role's numbering.
 */
export function buildMapping(parties, rules, existing = {}) {
  const generic = new Set(rules.generic);
  const roles = new Map();
  parties.forEach((l) => {
    const cp = l.counterparty || '';
    if (cp && !roles.has(cp) && !generic.has(cp.toLowerCase())) roles.set(cp, roleOf(l.txnType, l.section, rules));
  });
  parties.forEach((l) => {
    const cp = l.counterparty || '';
    if (cp && roles.get(cp) === 'Party') {
      const r = roleOf(l.txnType, l.section, rules);
      if (r !== 'Party') roles.set(cp, r);
    }
  });
  const out = { ...existing };
  const counters = { Customer: 0, Supplier: 0, Party: 0 };
  Object.values(existing).forEach((tok) => {
    const [role, num] = tok.split(' ');
    counters[role] = Math.max(counters[role] || 0, Number(num) || 0);
  });
  // Python's sorted() on str orders by code point; so does a plain comparison.
  [...roles.keys()].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0)).forEach((name) => {
    if (out[name]) return;
    const role = roles.get(name);
    counters[role] += 1;
    out[name] = `${role} ${pad3(counters[role])}`;
  });
  return out;
}

const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** scrub._name_regex: every name of 4+ characters, as a whole word, any case. */
export function nameRegex(names) {
  const list = [...new Set(names.filter((n) => n.length >= 4))].sort((a, b) => b.length - a.length);
  if (!list.length) return null;
  return new RegExp(`(?<![\\p{L}\\p{N}_])(?:${list.map(escapeRe).join('|')})(?![\\p{L}\\p{N}_])`, 'giu');
}

export function compilePatterns(rules) {
  return rules.patterns.map((p) => ({ label: p.label, token: p.token, re: new RegExp(p.source, p.flags) }));
}

const bump = (counts, k, n = 1) => { counts[k] = (counts[k] || 0) + n; };

/** scrub.mask_text: names first, then the personal-data patterns. */
export function maskText(text, lookupLower, nameRe, patterns, counts) {
  if (!text) return text;
  let out = text;
  if (nameRe) {
    out = out.replace(nameRe, (m) => { bump(counts, 'names'); return lookupLower.get(m.toLowerCase()) || '[name]'; });
  }
  patterns.forEach(({ label, token, re }) => {
    re.lastIndex = 0;
    out = out.replace(re, () => { bump(counts, label); return token; });
  });
  return out;
}

export function isMasked(value, rules) {
  const v = String(value || '').trim();
  return !v || new RegExp(rules.token).test(v) || rules.generic.includes(v.toLowerCase()) || v === '[masked]' || v === '[name]';
}

/** Columns a user may mark sensitive: the text columns that aren't structure. */
export function textColumns(kind, headers, cols) {
  const structural = new Set((STRUCTURAL[kind] || []).map((k) => cols[k]).filter(Boolean));
  return headers.filter((h) => !structural.has(h) && h !== cols.counterparty);
}

/**
 * Mask one parsed file. Ledger and bank files: the counterparty column becomes
 * tokens; memo, description and any other text column have names and personal
 * data masked; columns marked sensitive become [masked]. Budget and reported
 * figures hold no names and are passed through.
 */
export function maskGrid({ kind, grid, headerIdx, headers, cols, mapping, rules, sensitive = [] }) {
  const counts = {};
  const preview = [];
  if (kind !== 'gl' && kind !== 'bank') return { grid, counts, preview, changedRows: 0 };
  const lookup = new Map(Object.entries(mapping).map(([k, v]) => [k.toLowerCase(), v]));
  const nameRe = nameRegex(Object.keys(mapping));
  const patterns = compilePatterns(rules);
  const textCols = new Set(textColumns(kind, headers, cols).map((h) => headers.indexOf(h)));
  const sens = new Set(sensitive.map((h) => headers.indexOf(h)).filter((i) => i >= 0));
  const cpIdx = kind === 'gl' && cols.counterparty ? headers.indexOf(cols.counterparty) : -1;
  let changedRows = 0;
  const out = grid.slice(0, headerIdx + 1).map((r) => [...r]);
  grid.slice(headerIdx + 1).forEach((row) => {
    const next = [...row];
    const changed = [];
    row.forEach((v, i) => {
      if (!v) return;
      if (sens.has(i)) {
        next[i] = '[masked]';
        bump(counts, 'sensitive column values');
      } else if (i === cpIdx) {
        const tok = mapping[String(v).trim()];
        if (tok) { next[i] = tok; bump(counts, 'names'); }
      } else if (textCols.has(i)) {
        next[i] = maskText(String(v), lookup, nameRe, patterns, counts);
      }
      if (next[i] !== v) changed.push(i);
    });
    if (changed.length) {
      changedRows += 1;
      if (preview.length < 25) {
        preview.push({
          before: Object.fromEntries(changed.map((i) => [headers[i], row[i]])),
          after: Object.fromEntries(changed.map((i) => [headers[i], next[i]])),
          date: cols.date ? row[headers.indexOf(cols.date)] : '',
          entity: cols.entity ? row[headers.indexOf(cols.entity)] : '',
        });
      }
    }
    out.push(next);
  });
  return { grid: out, counts, preview, changedRows };
}

/** Counterparty values still unmasked: any means the upload is blocked. */
export function unmaskedCounterparties(grid, headerIdx, headers, cols, rules) {
  if (!cols.counterparty) return [];
  const i = headers.indexOf(cols.counterparty);
  return grid.slice(headerIdx + 1).map((r) => r[i]).filter((v) => !isMasked(v, rules));
}

const needsQuote = /[",\r\n]|^\s|\s$/;
export function toCsv(grid) {
  return grid.map((row) => row.map((c) => {
    const s = c == null ? '' : String(c);
    return needsQuote.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  }).join(',')).join('\r\n');
}

/** Replace tokens with real names, on this screen only. */
export function makeUnmask(mapping) {
  const reverse = new Map(Object.entries(mapping || {}).map(([name, tok]) => [tok, name]));
  if (!reverse.size) return (t) => t;
  return (text) => (typeof text === 'string'
    ? text.replace(/\b(Customer|Supplier|Party) \d{3,}\b/g, (tok) => reverse.get(tok) || tok)
    : text);
}
