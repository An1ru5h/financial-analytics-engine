import React, { useState } from 'react';

const STATUS = {
  ok: { label: 'Totals tie', cls: 'bg-emerald-50 text-emerald-800 border-emerald-200', dot: 'bg-emerald-500' },
  warn: { label: 'Totals tie, but some rows did not match', cls: 'bg-amber-50 text-amber-900 border-amber-200', dot: 'bg-amber-500' },
  fail: { label: 'Totals do not tie. Check before using this output', cls: 'bg-rose-50 text-rose-800 border-rose-200', dot: 'bg-rose-500' },
};

export const fmt = (v) => {
  if (v === null || v === undefined) return '';
  if (typeof v === 'number') return v.toLocaleString(undefined, { maximumFractionDigits: 2 });
  return String(v);
};

export function StatusBanner({ status, children }) {
  const s = STATUS[status] || STATUS.ok;
  return (
    <div className={`flex items-start gap-2 px-3 py-2 rounded-lg border text-sm ${s.cls}`} role="status">
      <span className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${s.dot}`} />
      <div><span className="font-semibold">{s.label}.</span> {children}</div>
    </div>
  );
}

function Section({ title, count, children, defaultOpen = false }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className="border border-slate-200 rounded-lg">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        className="w-full flex items-center justify-between px-3 py-2 text-sm font-semibold text-slate-800 hover:bg-slate-50">
        <span>{title}{count !== undefined && <span className="ml-1.5 font-normal text-slate-500">({count})</span>}</span>
        <span className="text-slate-400">{open ? '−' : '+'}</span>
      </button>
      {open && <div className="px-3 pb-3 text-sm">{children}</div>}
    </div>
  );
}

function MiniTable({ rows }) {
  if (!rows || rows.length === 0) return <p className="text-slate-500">None.</p>;
  const cols = Object.keys(rows[0]);
  return (
    <div className="overflow-x-auto">
      <table className="text-xs min-w-full">
        <thead><tr>{cols.map((c) => <th key={c} className="text-left font-semibold text-slate-600 pr-4 py-1">{c}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i} className="border-t border-slate-100">{cols.map((c) => <td key={c} className="pr-4 py-1 text-slate-800 whitespace-nowrap">{fmt(r[c])}</td>)}</tr>
        ))}</tbody>
      </table>
    </div>
  );
}

export default function ResultPanel({ result }) {
  if (!result) return null;
  const failing = result.reconciliation.filter((r) => r.status === 'fail');
  const unmatched = result.joins.reduce((n, j) => n + j.unmatched_primary_rows + j.unmatched_other_rows, 0);
  return (
    <div className="space-y-3">
      <StatusBanner status={result.status}>
        {result.total_rows.toLocaleString()} output rows.
        {unmatched > 0 && ` ${unmatched.toLocaleString()} rows had no match. They're listed in the join report, not dropped silently.`}
        {failing.length > 0 && ` ${failing.map((f) => `${f.column} (${f.stage}) is off by ${fmt(f.difference)}`).join('; ')}.`}
      </StatusBanner>

      {result.joins.length > 0 && (
        <Section title="Join report" count={result.joins.length} defaultOpen={unmatched > 0 || failing.length > 0}>
          <div className="space-y-4">
            {result.joins.map((j, i) => (
              <div key={i} className="space-y-2">
                <p className="text-slate-800">
                  <span className="font-semibold">{j.right_label}</span> on {j.left_on.map((l, k) => `${l} = ${j.right_on[k]}`).join(', ')}:{' '}
                  {j.matched_rows.toLocaleString()} matched, {j.unmatched_primary_rows.toLocaleString()} primary rows unmatched (kept),{' '}
                  {j.unmatched_other_rows.toLocaleString()} {j.right_label} rows unmatched {j.how === 'outer' ? '(kept)' : '(not in output)'}.
                </p>
                {j.duplicate_keys_on_other_side > 0 && (
                  <p className="text-rose-700">
                    {j.duplicate_keys_on_other_side} key value(s) repeat in {j.right_label}, which duplicates primary rows. De-duplicate it or pick a different key.
                  </p>
                )}
                {j.unmatched_primary_keys.length > 0 && (<><p className="text-xs font-semibold text-slate-600">Primary keys with no match</p><MiniTable rows={j.unmatched_primary_keys} /></>)}
                {j.unmatched_other_sample.length > 0 && (<><p className="text-xs font-semibold text-slate-600">{j.right_label} rows with no match</p><MiniTable rows={j.unmatched_other_sample} /></>)}
              </div>
            ))}
          </div>
        </Section>
      )}

      <Section title="Reconciliation" count={result.reconciliation.length} defaultOpen={failing.length > 0}>
        <MiniTable rows={result.reconciliation.map((r) => ({
          Stage: r.stage, Column: r.column, Expected: r.expected, Actual: r.actual, Difference: r.difference,
          Status: r.status === 'ok' ? 'Ties' : 'Does not tie', Note: r.explanation,
        }))} />
      </Section>

      <Section title="Mapping log" count={result.log.length}>
        <ol className="list-decimal pl-5 space-y-1 text-slate-800">{result.log.map((l, i) => <li key={i}>{l}</li>)}</ol>
      </Section>

      <div className="border border-slate-200 rounded-lg overflow-hidden">
        <div className="px-3 py-2 text-sm font-semibold text-slate-800 bg-slate-50 border-b border-slate-200">
          Output preview <span className="font-normal text-slate-500">(first {Math.min(result.rows.length, result.total_rows)} of {result.total_rows.toLocaleString()} rows)</span>
        </div>
        <div className="overflow-auto max-h-96">
          <table className="text-xs min-w-full">
            <thead className="sticky top-0 bg-white"><tr>{result.columns.map((c) => <th key={c} className="text-left font-semibold text-slate-600 px-3 py-1.5 whitespace-nowrap">{c}</th>)}</tr></thead>
            <tbody>{result.rows.map((r, i) => (
              <tr key={i} className="border-t border-slate-100">{result.columns.map((c) => (
                <td key={c} className={`px-3 py-1 whitespace-nowrap ${typeof r[c] === 'number' ? 'text-right tabular-nums' : ''} ${r[c] === null ? 'bg-amber-50/60' : ''}`}>{fmt(r[c])}</td>
              ))}</tr>
            ))}</tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
