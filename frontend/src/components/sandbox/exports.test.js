import { auditCsv, auditJson, receipt } from './exports';

const audit = [
  { seq: 1, at: '2026-12-11T00:00:00+00:00', step: '1. Upload', action: 'Read masked general ledger', data: { file: 'gl.csv', rows: 3 },
    rule: null, reason: 'Masked on your computer', outcome: '3 rows read, "quoted", with comma', by: 'me', prev_hash: '0'.repeat(64), hash: 'a'.repeat(64) },
  { seq: 2, at: '2026-12-11T00:01:00+00:00', step: '5. Exceptions', action: 'Flagged: Supplier 001 paid twice', data: { txn_ids: ['x'] },
    rule: { id: 'B', name: 'Duplicates', params: { window_days: 7 } }, reason: 'Two invoices\nseven days apart', outcome: '', by: '', prev_hash: 'a'.repeat(64), hash: 'b'.repeat(64) },
];
const session = {
  id: 'abcdef123456', source: 'upload', quarter: '2026-Q4', created_at: '2026-12-11T00:00:00+00:00', masked_in: 'browser',
  ai_enabled: false, audit, summary: { audit_chain_ok: true },
  files: { gl: { kind: 'gl', label: 'General ledger', parts: [{ filename: 'gl.csv', rows: 3, sha256: 'c'.repeat(64), original_sha256: 'd'.repeat(64), masked_in: 'browser', mask_counts: { names: 4 } }] } },
};

// A minimal CSV reader that honours quotes, to check the export round-trips.
function parseCsv(text) {
  const rows = [];
  let row = []; let cell = ''; let q = false;
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i];
    if (q) {
      if (c === '"' && text[i + 1] === '"') { cell += '"'; i += 1; } else if (c === '"') q = false; else cell += c;
    } else if (c === '"') q = true;
    else if (c === ',') { row.push(cell); cell = ''; } else if (c === '\r') { /* skip */ } else if (c === '\n') { row.push(cell); rows.push(row); row = []; cell = ''; } else cell += c;
  }
  return rows;
}

test('the audit CSV has every entry, with quoting intact', () => {
  const rows = parseCsv(auditCsv(audit));
  expect(rows).toHaveLength(3);
  expect(rows[0]).toEqual(['seq', 'at_utc', 'step', 'action', 'by', 'data', 'rule', 'reason', 'outcome', 'prev_hash', 'hash']);
  expect(rows[1][8]).toBe('3 rows read, "quoted", with comma');
  expect(rows[2][7]).toBe('Two invoices\nseven days apart');
  expect(JSON.parse(rows[2][6]).params.window_days).toBe(7);
  expect(rows[2][10]).toBe('b'.repeat(64));
});

test('the audit CSV keeps tokens unless a name function is given', () => {
  expect(auditCsv(audit)).toContain('Supplier 001');
  const named = auditCsv(audit, (t) => t.replace('Supplier 001', 'Acme Pty Ltd'));
  expect(named).toContain('Acme Pty Ltd');
  expect(named).not.toContain('Supplier 001');
});

test('the audit JSON has every entry, the hashes and how to verify them', () => {
  const j = JSON.parse(auditJson(session));
  expect(j.entries).toHaveLength(2);
  expect(j.entries.map((e) => e.hash)).toEqual(['a'.repeat(64), 'b'.repeat(64)]);
  expect(j.how_to_verify.join(' ')).toMatch(/sort_keys=True/);
  expect(j.verify_script_python).toMatch(/hashlib.sha256/);
  expect(j.chain_ok_on_server).toBe(true);
});

test('the receipt lists the files, both hashes, and that nothing went to the AI', () => {
  const r = JSON.parse(receipt(session, { hadNames: true }));
  expect(r.files[0].parts[0]).toMatchObject({ file: 'gl.csv', original_sha256: 'd'.repeat(64), uploaded_sha256: 'c'.repeat(64) });
  expect(r.files[0].parts[0].masked_in).toMatch(/your browser/);
  expect(r.sent_to_ai).toMatch(/^Nothing/);
  expect(r.names).toMatch(/never sent/);
  expect(r.audit_log).toEqual({ entries: 2, chain_ok: true, last_hash: 'b'.repeat(64) });
});

test('the receipt records the AI provider and fields when AI wording was on', () => {
  const r = JSON.parse(receipt({ ...session, ai_enabled: true }, {
    payloadInfo: { provider: 'Groq', host: 'api.groq.com', model: 'm', fields: ['account', 'drivers'] },
  }));
  expect(r.sent_to_ai).toMatchObject({ provider: 'Groq', fields: ['account', 'drivers'] });
});
