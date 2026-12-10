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

function FileCard({ spec, file, quarter, error, canUpload, onUpload, busy }) {
  const [drag, setDrag] = useState(false);
  const [showFormat, setShowFormat] = useState(false);
  useEffect(() => { if (error) setShowFormat(true); }, [error]);
  const pick = (f) => f && onUpload(spec.kind, f);
  return (
    <div
      onDragOver={(e) => { if (canUpload) { e.preventDefault(); setDrag(true); } }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); if (canUpload) pick(e.dataTransfer.files[0]); }}
      className={`rounded-xl border-2 border-dashed p-4 transition-colors ${drag ? 'border-blue-400 bg-blue-50' : file ? 'border-emerald-300 bg-emerald-50/40' : 'border-slate-200 bg-white'}`}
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
          <p className="font-medium text-slate-900 break-all">{file.filename}</p>
          <p>{file.rows.toLocaleString()} rows read · SHA-256 {file.sha256.slice(0, 12)}…</p>
          {file.issues.map((i, n) => (
            <p key={n} className={i.level === 'warning' ? 'text-amber-800' : 'text-slate-500'}>{i.message}</p>
          ))}
        </div>
      ) : null}
      {error && (
        <div role="alert" className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-900 leading-snug">
          <p className="font-semibold">{error.filename ? `${error.filename} couldn't be read` : 'That file couldn\'t be read'}</p>
          <p className="mt-0.5">{error.message}</p>
        </div>
      )}
      {canUpload && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <label className="inline-flex items-center gap-2 text-sm font-semibold text-blue-700 cursor-pointer">
            <input type="file" accept=".csv,.xlsx,.xls,.txt" className="sr-only" disabled={busy}
              onChange={(e) => { pick(e.target.files[0]); e.target.value = ''; }} />
            {file ? 'Replace file' : 'Choose a CSV or Excel file'}
            <span className="font-normal text-slate-500">or drop it here</span>
          </label>
          <button type="button" onClick={() => setShowFormat((v) => !v)} aria-expanded={showFormat}
            className="text-xs font-semibold text-slate-600 hover:text-slate-900">
            {showFormat ? 'Hide file format' : 'What this file needs'}
          </button>
        </div>
      )}
      {canUpload && showFormat && <FormatGuide kind={spec.kind} quarter={quarter} />}
    </div>
  );
}

export function UploadStep({ session, busy, canUseOwnFiles, fileErrors = {}, onStartSample, onStartUpload, onUpload, onNext, onRequestSignIn }) {
  const [quarter, setQuarter] = useState('2026-Q4');
  const files = session?.files || {};
  const isUpload = session?.source === 'upload';
  const ready = files.gl && files.reported;

  return (
    <div>
      <StepHeader number={1} title="Bring one quarter of data into a sandbox">
        Export a past quarter from your ledger, or load the sample company. Files are read in memory for this session only
        and are deleted when you end it.
      </StepHeader>

      {!session && (
        <div className="grid md:grid-cols-2 gap-4">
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
              General ledger, bank statement, budget and the figures you reported, as CSV or Excel.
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
        </div>
      )}

      {session && (
        <>
          <div className="flex items-center gap-2 mb-3 text-sm text-slate-600">
            <Badge tone={isUpload ? 'blue' : 'dark'}>{isUpload ? 'Your files' : 'Sample company'}</Badge>
            <span>Quarter {session.quarter.replace('-', ' ')}</span>
          </div>
          <div className="grid md:grid-cols-2 gap-3">
            {FILES.map((spec) => (
              <FileCard key={spec.kind} spec={spec} file={files[spec.kind]} busy={busy}
                quarter={session.quarter} error={fileErrors[spec.kind]}
                canUpload={isUpload && !(session.scrubbed && (spec.kind === 'gl' || spec.kind === 'bank'))}
                onUpload={onUpload} />
            ))}
          </div>
          <div className="mt-5 flex items-center gap-3">
            <Button onClick={onNext} disabled={!ready || busy}>Continue to scrubbing</Button>
            {!ready && <span className="text-sm text-slate-500">Add the general ledger and the reported figures to continue.</span>}
          </div>
        </>
      )}

      <p className="mt-6 text-xs text-slate-500">
        Connectors: coming soon. NetSuite first, so the quarter can be pulled directly instead of exported.
      </p>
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

export function ScrubStep({ session, busy, onApply, onNext, onError }) {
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
        is always marked “Likely”, never “Confirmed”.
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
