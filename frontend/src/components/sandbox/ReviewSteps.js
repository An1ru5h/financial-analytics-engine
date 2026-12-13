import React, { useState } from 'react';
import { aud, audSigned, Badge, Button, Card, downloadText, duration, monthName, Stat, StepHeader, useNames } from './ui';
import { auditCsv, auditJson, receipt } from './exports';

function RuleEditor({ rule, busy, onSave }) {
  const [values, setValues] = useState(() => Object.fromEntries(Object.entries(rule.params).map(([k, p]) => [k, p.value])));
  const changed = Object.entries(rule.params).some(([k, p]) => Number(values[k]) !== p.value);
  return (
    <Card className="p-4 scroll-mt-24">
      <div className="flex items-center gap-2" id={`rule-${rule.id}`}>
        <Badge tone="dark">{rule.letter}</Badge>
        <p className="text-sm font-semibold text-slate-900">{rule.name}</p>
      </div>
      <p className="text-xs text-slate-500 mt-1 leading-snug">{rule.description}</p>
      <div className="mt-3 space-y-2">
        {Object.entries(rule.params).map(([k, p]) => (
          <label key={k} className="flex items-center justify-between gap-3 text-sm">
            <span className="text-slate-700">{p.label}</span>
            <input type="number" min={p.min} max={p.max} value={values[k]}
              onChange={(e) => setValues((v) => ({ ...v, [k]: e.target.value }))}
              className="w-28 border border-slate-300 rounded-lg px-2 py-1 text-right tabular-nums" />
          </label>
        ))}
      </div>
      <Button className="mt-3" variant={changed ? 'primary' : 'secondary'} disabled={!changed || busy}
        onClick={() => onSave(rule.id, Object.fromEntries(Object.entries(values).map(([k, v]) => [k, Number(v)])))}>
        Save and re-run
      </Button>
    </Card>
  );
}

function describeRule(rule) {
  if (!rule) return '—';
  const params = Object.entries(rule.params || {}).map(([k, v]) => `${k}=${Array.isArray(v) ? v.join(', ') || 'none' : v}`).join(', ');
  const prev = rule.previous && Object.keys(rule.previous).length
    ? ` (was ${Object.entries(rule.previous).map(([k, v]) => `${k}=${v}`).join(', ')})` : '';
  return `${rule.name}${params ? `: ${params}` : ''}${prev}`;
}

function describeData(d, n = (t) => t) {
  return Object.entries(d || {}).map(([k, v]) => {
    if (typeof v === 'string') return `${k}: ${n(v)}`;
    if (k === 'sha256') return `sha256 ${String(v).slice(0, 12)}…`;
    if (Array.isArray(v)) return `${k}: ${v.join(', ') || 'none'}`;
    return `${k}: ${typeof v === 'number' ? v.toLocaleString() : v}`;
  }).join(' · ');
}

function AuditDownloads({ session, hasMapping }) {
  const n = useNames();
  const [named, setNamed] = useState(false);
  const fn = named && hasMapping ? n : undefined;
  const base = `sidwell-audit-${session.quarter}-${session.id.slice(0, 8)}${fn ? '-names' : ''}`;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button variant="secondary" className="!py-1.5 !text-xs" onClick={() => downloadText(`${base}.csv`, auditCsv(session.audit, fn), 'text/csv')}>Download CSV</Button>
      <Button variant="secondary" className="!py-1.5 !text-xs" onClick={() => downloadText(`${base}.json`, auditJson(session, fn), 'application/json')}
        title="Includes each entry's hash and how to check the chain yourself">Download JSON (with hash chain)</Button>
      {hasMapping && (
        <label className="inline-flex items-center gap-1.5 text-xs text-slate-600">
          <input type="checkbox" checked={named} onChange={(e) => setNamed(e.target.checked)} />
          Real names in the download (built on this computer; hashes only verify on the token copy)
        </label>
      )}
    </div>
  );
}

export function AuditStep({ session, busy, hasMapping, onSaveRule, onNext }) {
  const n = useNames();
  const [filter, setFilter] = useState('');
  const log = [...session.audit].reverse().filter((e) => !filter || e.step.startsWith(filter));
  const steps = [...new Set(session.audit.map((e) => e.step))].sort();
  return (
    <div>
      <StepHeader number={7} title="Audit log, with the why">
        Every action: what was done, when, on which data, and the rule and settings (or the reason) behind it. Change a
        rule below and it re-runs; the log records the old and new settings and how the result changed.
      </StepHeader>

      <div className="grid md:grid-cols-3 gap-3 mb-6">
        {session.rules.map((r) => <RuleEditor key={`${r.id}-${JSON.stringify(r.params)}`} rule={r} busy={busy} onSave={onSaveRule} />)}
      </div>

      <div className="flex flex-wrap items-center gap-2 mb-2">
        <h3 className="text-sm font-semibold text-slate-900 mr-2">{session.audit.length} entries</h3>
        {session.summary && (session.summary.audit_chain_ok
          ? <Badge tone="green" title="Each entry's hash includes the previous one, so an edited or removed entry breaks the chain">Hash chain intact</Badge>
          : <Badge tone="red">Hash chain broken</Badge>)}
        <select value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter by step"
          className="ml-auto border border-slate-300 rounded-lg px-2 py-1.5 text-sm">
          <option value="">All steps</option>
          {steps.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
      </div>
      <div className="mb-3"><AuditDownloads session={session} hasMapping={hasMapping} /></div>
      <div className="overflow-x-auto border border-slate-200 rounded-2xl bg-white">
        <table className="min-w-full text-xs">
          <thead className="bg-slate-50 text-left text-slate-500">
            <tr>{['#', 'When (UTC)', 'Step', 'What', 'On which data', 'Rule / settings', 'Why', 'Result'].map((h) => <th key={h} className="px-3 py-2 font-semibold">{h}</th>)}</tr>
          </thead>
          <tbody className="divide-y divide-slate-100 align-top">
            {log.map((e) => (
              <tr key={e.seq}>
                <td className="px-3 py-2 text-slate-400 tabular-nums">{e.seq}</td>
                <td className="px-3 py-2 whitespace-nowrap tabular-nums">{e.at.replace('T', ' ').replace('+00:00', '')}</td>
                <td className="px-3 py-2 whitespace-nowrap">{e.step}</td>
                <td className="px-3 py-2 font-medium text-slate-900">{n(e.action)}{e.by ? <span className="block font-normal text-slate-500">by {e.by}</span> : null}</td>
                <td className="px-3 py-2 text-slate-600 max-w-[220px]">{describeData(e.data, n) || '—'}</td>
                <td className="px-3 py-2 text-slate-600 max-w-[240px]">{describeRule(e.rule)}</td>
                <td className="px-3 py-2 text-slate-600 max-w-[220px]">{n(e.reason) || '—'}</td>
                <td className="px-3 py-2 text-slate-900 max-w-[180px]">{n(e.outcome) || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="mt-5"><Button onClick={onNext}>Summary</Button></div>
    </div>
  );
}

function ActionNote({ action }) {
  const n = useNames();
  return (
    <span className="ml-1.5 text-slate-600">
      {' '}<Badge tone={action ? 'blue' : 'slate'}>{action ? action.label : 'Open'}</Badge>
      {action?.note ? <span> {n(action.note)} ({action.by})</span> : null}
    </span>
  );
}

export function SummaryStep({ session, busy, hasMapping, payloadInfo, onExport, onEnd }) {
  const n = useNames();
  const downloadReceipt = () => downloadText(`sidwell-data-handling-${session.quarter}-${session.id.slice(0, 8)}.json`,
    receipt(session, { payloadInfo, hadNames: hasMapping }), 'application/json');
  const s = session.summary;
  const r = session.results;
  const mismatches = r.tieout.filter((t) => t.status === 'mismatch' && t.entity !== 'Group');
  const issues = r.exceptions.filter((f) => f.severity === 'issue');
  return (
    <div>
      <div className="no-print"><StepHeader number={8} title="Summary" /></div>
      <div id="sandbox-print" className="space-y-5">
        <div className="print-only mb-2">
          <p className="text-lg font-bold">Sidwell quarter review · {session.source === 'sample' ? 'Coastal Range Group (sample company)' : session.source === 'connection' ? 'Connected ledger' : 'Your files'} · {session.quarter.replace('-', ' ')}</p>
          <p className="text-xs text-slate-500">Generated {new Date().toLocaleString('en-AU')} from an in-memory session. {session.source === 'sample' ? ' All names were scrubbed before processing.'
            : session.masked_in === 'server' ? ' The ledger was masked on Sidwell’s server as it was pulled; other files were masked on the uploader’s computer.'
              : ' Names were masked on the uploader’s computer before upload.'}{hasMapping ? ' Real names on this copy were put back by that computer.' : ''}</p>
        </div>
        <Card className="grid grid-cols-2 md:grid-cols-4 divide-x divide-slate-100">
          <Stat label="Time taken" value={duration(s.elapsed_seconds)} sub={`first results after ${duration(s.time_to_results_seconds)}`} />
          <Stat label="Figures reproduced" value={`${s.figures_matched}/${s.figures_compared}`} sub={`${s.figures_mismatched} don’t match (${s.mismatches_explained} of ${s.entity_mismatches} entity-level explained)`} tone={s.figures_mismatched ? 'red' : 'green'} />
          <Stat label="Issues found" value={s.issues_found} sub={Object.entries(s.issues_by_rule).filter(([, n]) => n).length + ' rules triggered'} tone={s.issues_found ? 'red' : 'green'} />
          <Stat label="Explanations signed off" value={`${s.signed_off}/${s.explanations}`} sub={s.signed_off === s.explanations ? 'All final' : 'The rest are drafts'} tone={s.signed_off === s.explanations ? 'green' : undefined} />
        </Card>

        <Card className="p-5">
          <h3 className="text-sm font-bold text-slate-900 mb-2">Figures that don’t match what was reported</h3>
          {mismatches.length === 0 ? <p className="text-sm text-slate-600">Every reported figure was reproduced.</p> : (
            <ul className="text-sm space-y-1.5">
              {mismatches.map((t) => (
                <li key={`${t.entity}${t.month}${t.figure}`}>
                  <span className="font-medium">{t.entity} · {t.figure} · {monthName(t.month)}</span>: reported {aud(t.reported)}, ledger {aud(t.calculated)} ({audSigned(t.difference)}).
                  {t.explained_by && <span className="text-slate-600"> {n(t.explained_by.text)}</span>}
                  <ActionNote action={t.action} />
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card className="p-5">
          <h3 className="text-sm font-bold text-slate-900 mb-2">Issues found</h3>
          {issues.length === 0 ? <p className="text-sm text-slate-600">None.</p> : (
            <ul className="text-sm space-y-1.5">
              {issues.map((f) => <li key={f.id}><span className="font-medium">Rule {f.letter} · {f.entity}</span>: {n(f.title)} ({aud(f.amount)})<ActionNote action={f.action} /></li>)}
            </ul>
          )}
        </Card>

        {s.actions && (
          <p className="text-xs text-slate-600">
            What was done about flags and figures that don’t match: {Object.entries(s.actions).map(([k, c]) => `${k} ${c}`).join(' · ')}.
          </p>
        )}

        <Card className="p-5">
          <h3 className="text-sm font-bold text-slate-900 mb-2">Explanations</h3>
          <ul className="text-sm space-y-3">
            {r.variances.map((v) => (
              <li key={v.key}>
                <p className="font-medium">{v.entity} · {v.account} · {monthName(v.month)}{' '}
                  {v.signoff?.status === 'signed_off' ? <Badge tone="green">Signed off by {v.signoff.by}</Badge> : <Badge tone="amber">Not signed off</Badge>}
                </p>
                <p className="text-slate-700 mt-0.5">{n(v.wording.text)}</p>
              </li>
            ))}
          </ul>
        </Card>
        <p className="text-xs text-slate-500">
          Audit log: {s.audit_entries} entries, hash chain {s.audit_chain_ok ? 'intact' : 'broken'}. Rule settings in force: {session.rules.map((x) => `${x.letter} ${Object.entries(x.params).map(([k, p]) => `${k}=${p.value}`).join(' ')}`).join('; ')}.
        </p>
        <div className="print-only">
          <h3 className="text-sm font-bold text-slate-900 mb-1">Audit log ({session.audit.length} entries)</h3>
          <table className="w-full text-[10px] border-collapse">
            <thead><tr className="text-left">{['#', 'When (UTC)', 'Step', 'What', 'Rule / settings', 'Why', 'Result', 'Hash'].map((h) => <th key={h} className="pr-2 py-0.5 border-b border-slate-300">{h}</th>)}</tr></thead>
            <tbody>
              {session.audit.map((e) => (
                <tr key={e.seq} className="align-top">
                  <td className="pr-2 py-0.5">{e.seq}</td>
                  <td className="pr-2 py-0.5 whitespace-nowrap">{e.at.replace('T', ' ').replace('+00:00', '')}</td>
                  <td className="pr-2 py-0.5">{e.step}</td>
                  <td className="pr-2 py-0.5">{n(e.action)}</td>
                  <td className="pr-2 py-0.5">{describeRule(e.rule)}</td>
                  <td className="pr-2 py-0.5">{n(e.reason)}</td>
                  <td className="pr-2 py-0.5">{n(e.outcome)}</td>
                  <td className="py-0.5 font-mono">{e.hash.slice(0, 10)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <div className="mt-5 flex flex-wrap gap-2 no-print">
        <Button onClick={onExport} disabled={busy}>Export to PDF</Button>
        <Button variant="secondary" onClick={downloadReceipt}>Download data-handling receipt</Button>
        <Button variant="secondary" onClick={onEnd} disabled={busy}>End session and delete the data</Button>
      </div>
    </div>
  );
}
