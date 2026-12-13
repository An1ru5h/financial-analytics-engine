import React, { useEffect, useState } from 'react';
import { apiFetch, API_ENDPOINTS } from '../../config/api';
import { Badge, Button, Card, StepHeader } from './ui';
import { FORMATS, GENERAL_RULES, downloadTemplate, quarterMonths } from './fileFormats';

const FILES = [
  { kind: 'gl', label: 'General ledger', hint: 'Every posting for the quarter: date, account, debit/credit. An entity column is optional.', required: true },
  { kind: 'reported', label: 'Reported figures', hint: 'What you already reported: revenue, COGS, gross margin, opex, net profit, cash by month.', required: true },
  { kind: 'bank', label: 'Bank statement', hint: 'Date, description, debit/credit (and balance if you have it).' },
  { kind: 'budget', label: 'Budget', hint: 'One row per account, one column per month.' },
];

const QUARTERS = ['2026-Q4', '2026-Q3', '2026-Q2', '2026-Q1', '2025-Q4'];

function FormatGuide({ kind, quarter }) {
  const fmt = FORMATS[kind];
  const example = fmt.example(quarter);
  return (
    <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-xs text-slate-700">
      <p className="leading-snug">{fmt.summary}</p>
      <table className="mt-2 w-full text-left">
        <thead className="text-slate-500">
          <tr>
            <th className="py-1 pr-2 font-semibold">Column</th>
            <th className="py-1 pr-2 font-semibold">Needed?</th>
            <th className="py-1 font-semibold">Notes</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-200 align-top">
          {fmt.columns.map((c) => (
            <tr key={c.name}>
              <td className="py-1 pr-2 font-medium text-slate-900 whitespace-nowrap">{c.name}</td>
              <td className="py-1 pr-2 whitespace-nowrap">
                {c.required === true ? <span className="font-semibold text-slate-900">Required</span>
                  : c.required === 'or' ? <span className="text-slate-900">One of these</span>
                    : <span className="text-slate-500">Optional</span>}
              </td>
              <td className="py-1 leading-snug">
                {c.note}
                {c.aka && <span className="block text-slate-500">Also read: {c.aka}</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-3 font-semibold text-slate-900">Example</p>
      <div className="mt-1 overflow-x-auto rounded border border-slate-200 bg-white">
        <table className="min-w-full text-[11px] font-mono">
          <tbody className="divide-y divide-slate-100">
            {example.map((row, i) => (
              <tr key={i} className={i === 0 ? 'bg-slate-100 font-semibold' : ''}>
                {row.map((cell, j) => <td key={j} className="px-2 py-1 whitespace-nowrap">{cell}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ul className="mt-3 list-disc pl-4 space-y-0.5 text-slate-500">
        {GENERAL_RULES.map((r) => <li key={r}>{r}</li>)}
        <li>Dates must fall in {quarterMonths(quarter).join(', ')}, the quarter you picked.</li>
      </ul>
      <button type="button" onClick={() => downloadTemplate(kind, quarter)}
        className="mt-3 text-sm font-semibold text-blue-700 hover:underline">
        Download a template (CSV)
      </button>
    </div>
  );
}

const MULTI = ['gl', 'bank'];

function FileCard({ spec, file, pending = [], quarter, error, canUpload, onPick, onRemovePending, busy }) {
  const [drag, setDrag] = useState(false);
  const [showFormat, setShowFormat] = useState(false);
  useEffect(() => { if (error) setShowFormat(true); }, [error]);
  const multi = MULTI.includes(spec.kind);
  const hasAny = Boolean(file) || pending.length > 0;
  const pick = (f, add) => f && onPick(spec.kind, f, add);
  const pulled = file?.masked_in === 'server';
  return (
    <div
      onDragOver={(e) => { if (canUpload) { e.preventDefault(); setDrag(true); } }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); if (canUpload) pick(e.dataTransfer.files[0], multi && hasAny); }}
      className={`rounded-xl border-2 border-dashed p-4 transition-colors ${drag ? 'border-blue-400 bg-blue-50' : file ? 'border-emerald-300 bg-emerald-50/40' : pending.length ? 'border-blue-200 bg-blue-50/30' : 'border-slate-200 bg-white'}`}
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-sm font-semibold text-slate-900">{spec.label}</p>
          <p className="text-xs text-slate-500 mt-0.5 leading-snug">{spec.hint}</p>
        </div>
        {spec.required ? <Badge tone="slate">Required</Badge> : <Badge>Optional</Badge>}
      </div>
      {file ? (
        <div className="mt-3 text-xs text-slate-700 space-y-1">
          {(file.parts || [file]).map((p, i) => (
            <div key={i}>
              <p className="font-medium text-slate-900 break-all">{p.filename || `Pulled from ${p.source}`}</p>
              <p>
                {Number(p.rows || 0).toLocaleString()} rows
                {p.sha256 ? ` · SHA-256 ${p.sha256.slice(0, 12)}…` : ''}
                {p.masked_in === 'browser' && ' · masked on your computer'}
                {p.masked_in === 'server' && ' · masked on Sidwell’s server as it was pulled'}
              </p>
            </div>
          ))}
          {(file.issues || []).map((i, n) => (
            <p key={n} className={i.level === 'warning' ? 'text-amber-800' : 'text-slate-500'}>{i.message}</p>
          ))}
        </div>
      ) : null}
      {pending.length > 0 && (
        <ul className="mt-3 text-xs space-y-1">
          {pending.map((p, i) => (
            <li key={i} className="flex items-center justify-between gap-2">
              <span className="break-all"><span className="font-medium text-slate-900">{p.file.name}</span>
                <span className="text-slate-500"> · on this computer, not uploaded{p.add ? ' · will be added' : file ? ' · will replace the uploaded file' : ''}</span></span>
              <button type="button" className="text-slate-500 hover:text-slate-900 font-semibold" onClick={() => onRemovePending(spec.kind, i)}>Remove</button>
            </li>
          ))}
        </ul>
      )}
      {error && (
        <div role="alert" className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-900 leading-snug">
          <p className="font-semibold">{error.filename ? `${error.filename} wasn’t uploaded` : 'That file wasn’t uploaded'}</p>
          <p className="mt-0.5">{error.message}</p>
        </div>
      )}
      {canUpload && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <label className="inline-flex items-center gap-2 text-sm font-semibold text-blue-700 cursor-pointer">
              <input type="file" accept=".csv,.xlsx,.xls,.txt" className="sr-only" disabled={busy}
                onChange={(e) => { pick(e.target.files[0], false); e.target.value = ''; }} />
              {hasAny ? 'Replace file' : 'Choose a CSV or Excel file'}
              {!hasAny && <span className="font-normal text-slate-500">or drop it here</span>}
            </label>
            {multi && hasAny && (
              <label className="inline-flex items-center gap-2 text-sm font-semibold text-blue-700 cursor-pointer">
                <input type="file" accept=".csv,.xlsx,.xls,.txt" className="sr-only" disabled={busy}
                  onChange={(e) => { pick(e.target.files[0], true); e.target.value = ''; }} />
                Add another {spec.kind === 'gl' ? 'ledger' : 'bank'} file
              </label>
            )}
          </div>
          <button type="button" onClick={() => setShowFormat((v) => !v)} aria-expanded={showFormat}
            className="text-xs font-semibold text-slate-600 hover:text-slate-900">
            {showFormat ? 'Hide file format' : 'What this file needs'}
          </button>
        </div>
      )}
      {pulled && <p className="mt-2 text-xs text-slate-500">This review’s ledger comes from the connected system.</p>}
      {canUpload && showFormat && <FormatGuide kind={spec.kind} quarter={quarter} />}
    </div>
  );
}

function LedgerPull({ busy, ledgers, onStart, onOpenConnectors }) {
  const [quarter, setQuarter] = useState('2026-Q4');
  const [ds, setDs] = useState('');
  useEffect(() => { if (ledgers?.length && !ds) setDs(String(ledgers[0].id)); }, [ledgers, ds]);
  if (ledgers == null) return <p className="text-sm text-slate-500 mt-4">Checking for connected ledgers…</p>;
  if (!ledgers.length) {
    return (
      <p className="text-sm text-slate-600 mt-3 leading-relaxed">
        No ledger is connected yet. Connect QuickBooks or NetSuite in{' '}
        {onOpenConnectors
          ? <button type="button" onClick={onOpenConnectors} className="font-semibold text-blue-700 hover:underline">Data sources</button>
          : 'Data sources'}, then come back.
      </p>
    );
  }
  return (
    <div className="mt-4 flex flex-wrap items-center gap-2">
      <select value={ds} onChange={(e) => setDs(e.target.value)} aria-label="Connected ledger"
        className="border border-slate-300 rounded-lg px-2.5 py-2 text-sm max-w-[220px]">
        {ledgers.map((l) => <option key={l.id} value={l.id}>{l.kind_name} · {l.name}</option>)}
      </select>
      <select value={quarter} onChange={(e) => setQuarter(e.target.value)} aria-label="Quarter to pull"
        className="border border-slate-300 rounded-lg px-2.5 py-2 text-sm">
        {QUARTERS.map((q) => <option key={q} value={q}>{q.replace('-', ' ')}</option>)}
      </select>
      <Button variant="secondary" onClick={() => onStart(Number(ds), quarter)} disabled={busy || !ds}>Pull this quarter</Button>
    </div>
  );
}

export function UploadStep({
  session, busy, canUseOwnFiles, fileErrors = {}, pending = {}, ledgers, onStartSample, onStartUpload, onStartLedger,
  onPick, onRemovePending, onMask, onNext, onRequestSignIn, onOpenConnectors,
}) {
  const [quarter, setQuarter] = useState('2026-Q4');
  const files = session?.files || {};
  const own = session && session.source !== 'sample';
  const isConnection = session?.source === 'connection';
  const ready = files.gl && files.reported && session?.scrubbed;
  const waiting = Object.values(pending).some((l) => l.length);
  const has = (k) => Boolean(files[k]) || (pending[k] || []).length > 0;
  const canMask = waiting && has('gl') && has('reported');

  return (
    <div>
      <StepHeader number={1} title="Bring one quarter of data into a sandbox">
        Export a past quarter from your ledger, pull it from a connected ledger, or load the sample company.
        {' '}Names in your files are replaced on your computer before upload; Sidwell’s server never receives them.
      </StepHeader>

      {!session && (
        <div className="grid md:grid-cols-3 gap-4">
          <Card className="p-5">
            <p className="text-sm font-bold text-slate-900">Sample company</p>
            <p className="text-sm text-slate-600 mt-1 leading-relaxed">
              Coastal Range Group: three Australian entities (Wholesale, Retail, Logistics), Oct–Dec 2026, AUD.
              About 1,100 ledger lines with a few real-world errors hidden in them.
            </p>
            <Button className="mt-4" onClick={onStartSample} disabled={busy}>Load sample company</Button>
          </Card>
          <Card className="p-5">
            <p className="text-sm font-bold text-slate-900">Your own exports</p>
            <p className="text-sm text-slate-600 mt-1 leading-relaxed">
              General ledger, bank statement, budget and the figures you reported, as CSV or Excel. Several ledger or
              bank files are fine, one per system or entity. Names are masked on your computer before upload.
            </p>
            {canUseOwnFiles ? (
              <div className="mt-4 flex items-center gap-2">
                <select value={quarter} onChange={(e) => setQuarter(e.target.value)} aria-label="Quarter"
                  className="border border-slate-300 rounded-lg px-2.5 py-2 text-sm">
                  {QUARTERS.map((q) => <option key={q} value={q}>{q.replace('-', ' ')}</option>)}
                </select>
                <Button variant="secondary" onClick={() => onStartUpload(quarter)} disabled={busy}>Start with my files</Button>
              </div>
            ) : (
              <Button variant="secondary" className="mt-4" onClick={onRequestSignIn}>Sign in to use your own files</Button>
            )}
          </Card>
          <Card className="p-5">
            <p className="text-sm font-bold text-slate-900">Pull from a connected ledger</p>
            <p className="text-sm text-slate-600 mt-1 leading-relaxed">
              Sidwell’s server reads the quarter’s postings from QuickBooks or NetSuite and masks the names there
              immediately, before anything is stored. Bank, budget and reported figures are still masked on your computer.
            </p>
            {canUseOwnFiles
              ? <LedgerPull busy={busy} ledgers={ledgers} onStart={onStartLedger} onOpenConnectors={onOpenConnectors} />
              : <Button variant="secondary" className="mt-4" onClick={onRequestSignIn}>Sign in to pull a ledger</Button>}
          </Card>
        </div>
      )}

      {session && (
        <>
          <div className="flex items-center gap-2 mb-3 text-sm text-slate-600">
            <Badge tone={own ? 'blue' : 'dark'}>{isConnection ? 'Connected ledger' : own ? 'Your files' : 'Sample company'}</Badge>
            <span>Quarter {session.quarter.replace('-', ' ')}</span>
          </div>
          <div className="grid md:grid-cols-2 gap-3">
            {FILES.map((spec) => (
              <FileCard key={spec.kind} spec={spec} file={files[spec.kind]} pending={pending[spec.kind]} busy={busy}
                quarter={session.quarter} error={fileErrors[spec.kind]}
                canUpload={own && !(isConnection && spec.kind === 'gl')}
                onPick={onPick} onRemovePending={onRemovePending} />
            ))}
          </div>
          <div className="mt-5 flex flex-wrap items-center gap-3">
            {own && waiting ? (
              <>
                <Button onClick={onMask} disabled={!canMask || busy}>Mask on this computer</Button>
                <span className="text-sm text-slate-500">
                  {canMask ? 'Nothing is uploaded until you’ve checked the masked files in the next step.'
                    : 'Add the general ledger and the reported figures to continue.'}
                </span>
              </>
            ) : (
              <>
                <Button onClick={onNext} disabled={!(own ? ready : files.gl && files.reported) || busy}>
                  {own ? 'Continue' : 'Continue to scrubbing'}
                </Button>
                {!files.gl && <span className="text-sm text-slate-500">Add the general ledger and the reported figures to continue.</span>}
                {files.gl && !files.reported && <span className="text-sm text-slate-500">Add the reported figures to continue.</span>}
              </>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function PreviewTable({ rows }) {
  if (!rows?.length) return <p className="text-sm text-slate-500">Nothing in the ledger needed masking.</p>;
  return (
    <div className="overflow-x-auto border border-slate-200 rounded-xl">
      <table className="min-w-full text-xs">
        <thead className="bg-slate-50 text-slate-500 text-left">
          <tr>
            <th className="px-3 py-2 font-semibold">Line</th>
            <th className="px-3 py-2 font-semibold">Before</th>
            <th className="px-3 py-2 font-semibold">After</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((r) => (
            <tr key={r.line_id} className="align-top">
              <td className="px-3 py-2 text-slate-500 whitespace-nowrap">{r.entity}<br />{r.date}</td>
              <td className="px-3 py-2">
                {r.before ? (
                  <>
                    <p className="font-medium text-rose-900 line-through decoration-rose-300">{r.before.counterparty}</p>
                    <p className="text-slate-600">{r.before.memo}</p>
                  </>
                ) : <p className="text-slate-400 italic">Discarded after scrubbing</p>}
              </td>
              <td className="px-3 py-2">
                <p className="font-medium text-emerald-900">{r.after.counterparty}</p>
                <p className="text-slate-600">{r.after.memo}</p>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CountBadges({ counts }) {
  const entries = Object.entries(counts || {}).filter(([k, v]) => v && k !== 'sensitive_columns');
  if (!entries.length) return <span className="text-sm text-slate-500">Nothing needed masking</span>;
  return entries.map(([k, v]) => <Badge key={k} tone="blue">{Number(v).toLocaleString()} {k}</Badge>);
}

const KIND_LABEL = Object.fromEntries(FILES.map((f) => [f.kind, f.label]));

function LocalFile({ r, sensitive, busy, onToggle }) {
  const [open, setOpen] = useState(r.kind === 'gl');
  const shown = r.preview || [];
  const cols = [...new Set(shown.flatMap((p) => Object.keys(p.before)))];
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-sm font-semibold text-slate-900">{KIND_LABEL[r.kind]} · <span className="font-normal break-all">{r.filename}</span></p>
          <p className="text-xs text-slate-500 mt-0.5">
            {r.rows.toLocaleString()} rows · {r.changedRows ? `${r.changedRows.toLocaleString()} rows changed` : 'no rows changed'}
            {' '}· original SHA-256 {r.originalSha256.slice(0, 12)}… · masked {r.maskedSha256.slice(0, 12)}…
          </p>
        </div>
        <div className="flex flex-wrap gap-1.5"><CountBadges counts={r.counts} /></div>
      </div>
      {r.textColumns.length > 0 && (
        <div className="mt-3">
          <p className="text-xs font-semibold text-slate-700">Mark a column as sensitive (its values become [masked])</p>
          <div className="flex flex-wrap gap-3 mt-1.5">
            {r.textColumns.map((c) => (
              <label key={c} className="inline-flex items-center gap-2 text-sm text-slate-700">
                <input type="checkbox" disabled={busy} checked={sensitive.includes(c)} onChange={() => onToggle(r.key, c)} />
                {c}
              </label>
            ))}
          </div>
        </div>
      )}
      {shown.length > 0 && (
        <div className="mt-3">
          <button type="button" className="text-xs font-semibold text-slate-600 hover:text-slate-900" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
            {open ? 'Hide' : 'Show'} before and after (first {shown.length} changed rows)
          </button>
          {open && (
            <div className="mt-2 overflow-x-auto border border-slate-200 rounded-xl">
              <table className="min-w-full text-xs">
                <thead className="bg-slate-50 text-slate-500 text-left">
                  <tr>
                    <th className="px-3 py-2 font-semibold">Row</th>
                    {cols.map((c) => <th key={c} className="px-3 py-2 font-semibold">{c}</th>)}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 align-top">
                  {shown.map((p, i) => (
                    <tr key={i}>
                      <td className="px-3 py-2 text-slate-500 whitespace-nowrap">{p.entity}{p.entity && <br />}{p.date}</td>
                      {cols.map((c) => (
                        <td key={c} className="px-3 py-2">
                          {c in p.before ? (
                            <>
                              <p className="text-rose-900 line-through decoration-rose-300">{p.before[c]}</p>
                              <p className="text-emerald-900 font-medium">{p.after[c]}</p>
                            </>
                          ) : null}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

/** Step 2 for the user's own files: the review happens here, in the browser. */
function LocalScrub({ session, masked, busy, hasMapping, onRemask, onUpload, onBack, onNext }) {
  const [sensitive, setSensitive] = useState(masked?.sensitive || {});
  useEffect(() => { setSensitive(masked?.sensitive || {}); }, [masked]);
  const toggle = (key, col) => {
    const cur = sensitive[key] || [];
    const next = { ...sensitive, [key]: cur.includes(col) ? cur.filter((c) => c !== col) : [...cur, col] };
    setSensitive(next);
    onRemask(next);
  };
  const report = session.scrub_report;
  const mapping = masked?.mapping || {};
  const roles = Object.values(mapping).reduce((m, t) => { const r = t.split(' ')[0]; m[r] = (m[r] || 0) + 1; return m; }, {});

  return (
    <div>
      <StepHeader number={2} title="Check the masking before anything is uploaded">
        Names in your files were replaced on this computer with stable tokens (Customer 001, Supplier 001), so duplicates
        and matches still work. Emails, phone numbers, ABN/TFN, bank and card numbers were masked too. The list of real
        names stays in this browser tab; Sidwell’s server only ever receives the masked files.
      </StepHeader>

      {masked ? (
        <>
          <Card className="p-4 mb-4">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Names replaced</p>
            <p className="text-sm text-slate-800 mt-1">
              {roles.Customer || 0} customers, {roles.Supplier || 0} suppliers{roles.Party ? `, ${roles.Party} other` : ''}
              {' '}· the name list is kept only in this tab’s memory and is gone when you reload or close it
            </p>
          </Card>
          {masked.errors.length > 0 && (
            <div role="alert" className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900">
              <p className="font-semibold">Nothing will be uploaded until these are fixed:</p>
              <ul className="list-disc pl-5 mt-1">
                {masked.errors.map((e) => <li key={e.key}><span className="font-medium">{e.filename}</span>: {e.message}</li>)}
              </ul>
            </div>
          )}
          <div className="space-y-3">
            {masked.results.map((r) => <LocalFile key={r.key} r={r} sensitive={sensitive[r.key] || []} busy={busy} onToggle={toggle} />)}
          </div>
          <div className="mt-5 flex flex-wrap items-center gap-3">
            <Button onClick={onUpload} disabled={busy || masked.errors.length > 0 || !masked.results.length}>Upload masked files</Button>
            <Button variant="secondary" onClick={onBack} disabled={busy}>Back to files</Button>
          </div>
        </>
      ) : session.scrubbed ? (
        <>
          <div className="grid md:grid-cols-3 gap-3 mb-5">
            <Card className="p-4">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Where names were masked</p>
              <p className="text-sm text-slate-800 mt-1">
                {session.masked_in === 'server' ? 'Ledger: on Sidwell’s server, as it was pulled. Other files: on your computer.' : 'On your computer, before upload'}
              </p>
            </Card>
            <Card className="p-4 md:col-span-2">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Masked</p>
              <div className="flex flex-wrap gap-1.5 mt-1.5"><CountBadges counts={report?.counts} /></div>
            </Card>
          </div>
          {!hasMapping && (
            <p className="text-sm text-slate-600 mb-4">
              Real names exist only in the browser tab that masked the files. This tab doesn’t have them, so you’ll see tokens.
            </p>
          )}
          <div className="flex items-center gap-3">
            <Badge tone="green">Masked · Sidwell’s server holds only the masked data</Badge>
            <Button onClick={onNext} disabled={!session.files.reported}>Continue</Button>
            {!session.files.reported && <span className="text-sm text-slate-500">Add the reported figures in step 1 first.</span>}
          </div>
        </>
      ) : (
        <div className="text-sm text-slate-600">
          Nothing has been masked yet. <Button variant="link" onClick={onBack}>Go back to choose your files</Button>
        </div>
      )}
    </div>
  );
}

export function ScrubStep({ session, masked, busy, hasMapping, onApply, onNext, onError, onRemask, onUploadMasked, onBack }) {
  if (session.source !== 'sample') {
    return <LocalScrub session={session} masked={masked} busy={busy} hasMapping={hasMapping} onRemask={onRemask}
      onUpload={onUploadMasked} onBack={onBack} onNext={onNext} />;
  }
  return <SampleScrub session={session} busy={busy} onApply={onApply} onNext={onNext} onError={onError} />;
}

function SampleScrub({ session, busy, onApply, onNext, onError }) {
  const [sensitive, setSensitive] = useState([]);
  const [report, setReport] = useState(session.scrub_report);
  const done = session.scrubbed;

  useEffect(() => {
    if (done) { setReport(session.scrub_report); return; }
    let cancelled = false;
    apiFetch(API_ENDPOINTS.sandboxScrubPreview(session.id), { method: 'POST', body: { sensitive } })
      .then((r) => { if (!cancelled) setReport(r); })
      .catch((e) => !cancelled && onError(e));
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session.id, done, sensitive.join('|')]);

  const toggle = (c) => setSensitive((s) => (s.includes(c) ? s.filter((x) => x !== c) : [...s, c]));
  const counts = report?.counts || {};

  return (
    <div>
      <StepHeader number={2} title="Scrub names and personal data before anything is processed">
        Customer and supplier names become stable pseudonyms (so duplicates and matches still work). Emails, phone numbers,
        ABN/TFN, bank and card numbers are masked. Every later step only ever sees the scrubbed data.
      </StepHeader>

      {report && (
        <div className="grid md:grid-cols-3 gap-3 mb-5">
          <Card className="p-4">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Pseudonyms</p>
            <p className="text-sm text-slate-800 mt-1">{report.pseudonyms.customers} customers, {report.pseudonyms.suppliers} suppliers{report.pseudonyms.other ? `, ${report.pseudonyms.other} other` : ''}</p>
          </Card>
          <Card className="p-4 md:col-span-2">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Masked</p>
            <div className="flex flex-wrap gap-1.5 mt-1.5">
              {Object.keys(counts).length === 0 && <span className="text-sm text-slate-500">Nothing yet</span>}
              {Object.entries(counts).map(([k, v]) => <Badge key={k} tone="blue">{v.toLocaleString()} {k}</Badge>)}
            </div>
          </Card>
        </div>
      )}

      {!done && (
        <Card className="p-4 mb-5">
          <p className="text-sm font-semibold text-slate-900">Mark any other column as sensitive</p>
          <p className="text-xs text-slate-500 mt-0.5">Its values are replaced with [masked] everywhere.</p>
          <div className="flex flex-wrap gap-3 mt-3">
            {(session.sensitive_candidates || []).map((c) => (
              <label key={c} className="inline-flex items-center gap-2 text-sm text-slate-700">
                <input type="checkbox" checked={sensitive.includes(c)} onChange={() => toggle(c)} />
                {c}
              </label>
            ))}
          </div>
        </Card>
      )}

      {report && (
        <div className="space-y-4">
          <div>
            <h3 className="text-sm font-semibold text-slate-900 mb-2">Ledger: before and after ({report.rows_changed.toLocaleString()} rows changed)</h3>
            <PreviewTable rows={report.preview} />
          </div>
          {report.bank_preview?.length > 0 && (
            <div>
              <h3 className="text-sm font-semibold text-slate-900 mb-2">Bank statement ({report.bank_lines_changed.toLocaleString()} lines changed)</h3>
              <div className="border border-slate-200 rounded-xl divide-y divide-slate-100 text-xs">
                {report.bank_preview.map((b) => (
                  <div key={b.id} className="px-3 py-2 grid md:grid-cols-2 gap-2">
                    {b.before
                      ? <span className="text-rose-900 line-through decoration-rose-300">{b.before}</span>
                      : <span className="text-slate-400 italic">Discarded after scrubbing</span>}
                    <span className="text-emerald-900">{b.after}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      <div className="mt-5 flex items-center gap-3">
        {done ? (
          <>
            <Badge tone="green">Scrubbed · the original values were discarded</Badge>
            <Button onClick={onNext}>Continue</Button>
          </>
        ) : (
          <Button onClick={() => onApply(sensitive)} disabled={busy || !report}>Apply scrubbing and continue</Button>
        )}
      </div>
    </div>
  );
}

export function ContextStep({ session, busy, onSave }) {
  const [answers, setAnswers] = useState(session.context || {});
  useEffect(() => { setAnswers(session.context || {}); }, [session.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const isSample = session.source === 'sample';
  return (
    <div>
      <StepHeader number={3} title="Tell Sidwell about the company">
        Seven short answers. They are used in the wording of every explanation, and any link between a note and the numbers
        is always marked “Likely”, never “Confirmed”. When a month is compared with actuals rather than budget, those
        links are listed to check and not counted as drivers.
        {isSample && ' The sample company’s answers are filled in; edit them to see the explanations change.'}
      </StepHeader>
      <div className="grid md:grid-cols-2 gap-4">
        {session.questions.map((q) => (
          <label key={q.id} className="block">
            <span className="text-sm font-semibold text-slate-900">{q.label}</span>
            <textarea
              value={answers[q.id] || ''}
              onChange={(e) => setAnswers((a) => ({ ...a, [q.id]: e.target.value }))}
              placeholder={q.placeholder}
              rows={3}
              className="mt-1.5 w-full border border-slate-300 rounded-xl px-3 py-2 text-sm text-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-200"
            />
          </label>
        ))}
      </div>
      <div className="mt-5">
        <Button onClick={() => onSave(answers)} disabled={busy}>
          {busy ? 'Working…' : session.results ? 'Save and re-run' : 'Save and reproduce the numbers'}
        </Button>
      </div>
    </div>
  );
}
