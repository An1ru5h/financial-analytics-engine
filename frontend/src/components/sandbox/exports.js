// Files built in the browser from the session the page already has: the audit
// log (CSV and JSON) and the data-handling receipt. Tokens are kept unless the
// caller passes a name function, which only this browser can provide.

const ident = (t) => t;
const HASHED = ['seq', 'at', 'step', 'action', 'data', 'rule', 'reason', 'outcome'];

function csvCell(v) {
  const s = v == null ? '' : typeof v === 'string' ? v : JSON.stringify(v);
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

function nameDeep(v, n) {
  if (typeof v === 'string') return n(v);
  if (Array.isArray(v)) return v.map((x) => nameDeep(x, n));
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, nameDeep(x, n)]));
  return v;
}

/** One row per audit entry, oldest first. */
export function auditCsv(audit, n = ident) {
  const head = ['seq', 'at_utc', 'step', 'action', 'by', 'data', 'rule', 'reason', 'outcome', 'prev_hash', 'hash'];
  const rows = audit.map((e) => [
    e.seq, e.at, e.step, n(e.action), e.by, nameDeep(e.data, n), nameDeep(e.rule, n), n(e.reason), n(e.outcome),
    e.prev_hash, e.hash,
  ]);
  return [head, ...rows].map((r) => r.map(csvCell).join(',')).join('\r\n') + '\r\n';
}

export const VERIFY_STEPS = [
  'Start with prev = 64 zeros.',
  'For each entry in order: body = json.dumps({k: entry[k] for k in ["seq", "at", "step", "action", "data", "rule", "reason", "outcome"]}, sort_keys=True), using Python\'s default separators.',
  'hash = sha256((prev + body).encode("utf-8")).hexdigest(). It must equal entry["hash"], and entry["prev_hash"] must equal prev.',
  'Set prev = entry["hash"] and continue. Any edited, removed or reordered entry breaks the chain from that point on.',
  'Verify the file as downloaded with tokens. A copy with real names won\'t verify, because the hashes were made over the tokens.',
];

export const VERIFY_PY = `import hashlib, json, sys
log = json.load(open(sys.argv[1]))["entries"]
prev = "0" * 64
for e in log:
    body = json.dumps({k: e[k] for k in ${JSON.stringify(HASHED)}}, sort_keys=True)
    assert e["prev_hash"] == prev and hashlib.sha256((prev + body).encode()).hexdigest() == e["hash"], e["seq"]
    prev = e["hash"]
print("chain intact:", len(log), "entries")`;

export function auditJson(session, n = ident) {
  const named = n !== ident;
  return JSON.stringify({
    session: session.id,
    source: session.source,
    quarter: session.quarter,
    exported_at: new Date().toISOString(),
    names: named ? 'real names, put back in this browser; hashes will not verify on this copy' : 'tokens, as held on Sidwell\'s server',
    chain_ok_on_server: session.summary ? session.summary.audit_chain_ok : null,
    how_to_verify: VERIFY_STEPS,
    verify_script_python: VERIFY_PY,
    entries: named ? session.audit.map((e) => nameDeep(e, n)) : session.audit,
  }, null, 2);
}

const PART_FIELDS = (p) => ({
  file: p.filename || null,
  pulled_from: p.source || null,
  pulled_at: p.pulled_at || null,
  rows: p.rows,
  original_sha256: p.original_sha256 || null,
  uploaded_sha256: p.sha256 || null,
  masked_in: p.masked_in === 'browser' ? 'your browser, before upload'
    : p.masked_in === 'server' ? 'Sidwell\'s server, as the ledger was pulled, before anything was stored'
      : 'Sidwell\'s server (sample company)',
  masked: p.mask_counts || null,
});

/** What was read, how it was masked, and what (if anything) went to the AI. */
export function receipt(session, { payloadInfo = null, hadNames = false } = {}) {
  const files = Object.values(session.files || {}).map((f) => ({
    kind: f.label || f.kind,
    parts: (f.parts || [f]).map(PART_FIELDS),
  }));
  let ai;
  if (!session.ai_enabled) ai = 'Nothing. AI wording was off; explanations were written by code on Sidwell\'s server.';
  else if (session.source === 'sample') ai = 'Nothing during this session. The sample company\'s AI wording was prepared in advance.';
  else {
    ai = {
      sent: 'One request per material variance, with masked fields only. No rows or files.',
      provider: payloadInfo ? payloadInfo.provider : null,
      host: payloadInfo ? payloadInfo.host : null,
      model: payloadInfo ? payloadInfo.model : null,
      fields: payloadInfo ? payloadInfo.fields : null,
    };
  }
  return JSON.stringify({
    title: 'Sidwell quarter review: data-handling receipt',
    generated_at: new Date().toISOString(),
    session: session.id,
    source: session.source,
    quarter: session.quarter,
    started_at: session.created_at,
    files,
    names: session.source === 'sample'
      ? 'Sample company: names were masked on Sidwell\'s server in step 2; the originals were discarded.'
      : `The list of real names was never sent to Sidwell's server${session.masked_in === 'server' ? ' by this browser (a pulled ledger was masked on the server as it was read, and the list was returned once to this browser)' : ''}. ${hadNames ? 'It is held in this browser tab\'s memory only and is not in this receipt.' : 'This browser tab doesn\'t hold it.'}`,
    sent_to_ai: ai,
    storage: 'In memory on Sidwell\'s server only. Deleted when the session is ended, or after 2 hours idle. Never used for model training.',
    audit_log: {
      entries: session.audit.length,
      chain_ok: session.summary ? session.summary.audit_chain_ok : null,
      last_hash: session.audit.length ? session.audit[session.audit.length - 1].hash : null,
    },
  }, null, 2);
}
