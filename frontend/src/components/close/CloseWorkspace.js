import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import CloseRunProgress, { CLOSE_PHASES } from './CloseRunProgress';
import InputsPanel from './InputsPanel';
import LedgerSetup, { LedgerFilesPanel } from './LedgerSetup';
import SourcePanel from './SourcePanel';
import { API_ENDPOINTS, apiDownload, apiFetch } from '../../config/api';
import { fmtExact, fmtPct, fmtSigned, fmtWhen, lastFullMonth, monthLabel } from './format';

const STEP_TONE = {
  done: 'bg-emerald-50 text-emerald-800',
  ready: 'bg-blue-50 text-blue-800',
  attention: 'bg-amber-50 text-amber-800',
  blocked: 'bg-rose-50 text-rose-800',
  waiting: 'bg-slate-100 text-slate-600',
};
const STEP_LABEL = { done: 'Done', ready: 'Ready', attention: 'Needs review', blocked: 'Breaks', waiting: 'Waiting' };

const EXC_STATUS = { open: 'Open', known_item: 'Known item', resolved: 'Resolved' };

/** How often the browser asks a running close how it is getting on. */
const RUN_POLL_MS = 1000;

function Badge({ tone = 'bg-slate-100 text-slate-700', children }) {
  return <span className={`text-[11px] font-semibold px-2 py-0.5 rounded-full whitespace-nowrap ${tone}`}>{children}</span>;
}

function Sparkle() {
  return (
    <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" className="shrink-0 text-blue-500">
      <path d="M12 2l1.8 6.2L20 10l-6.2 1.8L12 18l-1.8-6.2L4 10l6.2-1.8z" />
    </svg>
  );
}

function CellButton({ selected, onClick, align = 'left', label, children }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      aria-pressed={selected}
      className={`w-full rounded-lg px-2 py-1.5 -mx-2 transition-colors ${align === 'right' ? 'text-right' : 'text-left'} ${
        selected ? 'bg-blue-50 ring-1 ring-blue-300' : 'hover:bg-slate-100'
      }`}
    >
      {children}
    </button>
  );
}

// --- sources for the side panel -----------------------------------------------

function snapshotRefs(state) {
  const run = state.run || {};
  return [
    { label: 'Ledger', detail: state.period.data_source?.name },
    { label: 'Read', detail: run.finished_at ? `${fmtWhen(run.finished_at)} · close run ${run.id}` : null },
    { label: 'Snapshot fingerprint', detail: run.snapshot_hash ? `SHA-256 ${run.snapshot_hash.slice(0, 16)}…` : null },
    { label: 'Mapping', detail: state.mapping?.label },
  ];
}

function numberSource(state, v, key) {
  const month = monthLabel(state.period.month);
  const ev = v.evidence || {};
  if (key === 'actual') {
    return {
      kind: 'number', title: `${v.account_name} · Actual, ${month}`, value: v.actual,
      basis: [
        `Sum of ${ev.postings_total ?? 0} ledger postings to this account in ${month}.`,
        'Agrees to the ledger\'s P&L for the account (tie-out "P&L agrees to GL postings").',
      ],
      refs: [...snapshotRefs(state), { label: 'Reporting line', detail: v.reporting_line }],
      postings: ev.postings, postingsTotal: ev.postings_total,
    };
  }
  if (key === 'budget') {
    return {
      kind: 'number', title: `${v.account_name} · Budget, ${month}`, value: v.budget,
      basis: [state.inputs.budget?.basis].filter(Boolean),
      refs: [{ label: 'Budget file', detail: state.inputs.budget?.label }],
      note: state.inputs.budget?.generated ? 'This is a generated demo budget, not a real plan.' : null,
    };
  }
  return {
    kind: 'number', title: `${v.account_name} · Prior month`, value: v.prior,
    basis: ['The account\'s P&L amount for the month before, from the same ledger read.'],
    refs: snapshotRefs(state),
  };
}

function explanationSource(state, v) {
  const ev = v.evidence || {};
  const drivers = (ev.drivers || []).filter((d) => d.change || d.this_month).map(
    (d) => `${d.counterparty}: ${fmtExact(d.this_month)} this month vs ${fmtExact(d.prior_month)} last month (${fmtSigned(d.change)}, ${d.postings} posting${d.postings === 1 ? '' : 's'})`,
  );
  return {
    kind: v.explained_by === 'ai' ? 'ai' : 'code',
    title: `${v.account_name} · Why it moved`,
    text: v.explanation,
    note: ev.rejected_reason
      ? `Sidwell's AI draft wasn't used (${ev.rejected_reason}). This sentence was built by code from the same facts.`
      : null,
    basis: [
      `Actual ${fmtExact(v.actual)} vs budget ${fmtExact(v.budget)}: ${fmtSigned(v.variance)} (${fmtPct(v.variance_pct)}); materiality threshold ${fmtExact(ev.threshold)}.`,
      ...drivers,
    ],
    refs: snapshotRefs(state),
    postings: ev.postings, postingsTotal: ev.postings_total, cited: ev.cited_txn_ids,
  };
}

// --- variance review -----------------------------------------------------------

function CommentCell({ v, editable, onSave }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(v.owner_comment || '');
  useEffect(() => setText(v.owner_comment || ''), [v.owner_comment]);
  if (editing) {
    return (
      <div className="space-y-1.5">
        <label className="sr-only" htmlFor={`c-${v.id}`}>Comment on {v.account_name}</label>
        <textarea
          id={`c-${v.id}`} value={text} onChange={(e) => setText(e.target.value)} rows={3}
          className="w-full text-sm border border-slate-300 rounded-lg p-2 focus:outline-none focus:ring-2 focus:ring-blue-500"
        />
        <div className="flex gap-1.5">
          <button type="button" onClick={async () => { await onSave(text); setEditing(false); }}
            className="text-xs font-semibold px-2.5 py-1.5 rounded-lg bg-slate-900 text-white">Save</button>
          <button type="button" onClick={() => { setText(v.owner_comment || ''); setEditing(false); }}
            className="text-xs font-semibold px-2.5 py-1.5 rounded-lg text-slate-600 hover:bg-slate-100">Cancel</button>
        </div>
      </div>
    );
  }
  if (v.owner_comment) {
    return (
      <div className="text-sm text-slate-700 leading-snug">
        {v.owner_comment}
        {editable && <button type="button" onClick={() => setEditing(true)} className="block mt-1 text-xs font-semibold text-blue-700 hover:text-blue-900">Edit</button>}
      </div>
    );
  }
  return editable && v.material ? (
    <button type="button" onClick={() => setEditing(true)} className="mt-1.5 text-xs font-semibold text-blue-700 hover:text-blue-900">Add comment</button>
  ) : <span className="block mt-1.5 text-slate-400">—</span>;
}

function VarianceTable({ state, selected, onSelect, onUpdate, editable }) {
  const blocked = state.viewer?.approval_blocked;
  const [materialOnly, setMaterialOnly] = useState(true);
  const all = state.variances;
  const rows = materialOnly ? all.filter((v) => v.material) : all;
  const isSel = (id, key) => selected && selected.id === id && selected.key === key;
  const p = state.period;

  return (
    <section aria-labelledby="var-h">
      <div className="flex flex-wrap items-end justify-between gap-3 mb-3">
        <div>
          <h2 id="var-h" className="text-base font-semibold text-slate-900">Variances vs budget</h2>
          <p className="text-xs text-slate-600 mt-0.5">
            Material = over max({fmtExact(p.materiality_abs)}, {Math.round(p.materiality_pct * 100)}% of budget). Click any number or sentence to see where it came from.
          </p>
        </div>
        <div role="group" aria-label="Filter lines" className="flex gap-1.5">
          {[['Material', true, all.filter((v) => v.material).length], ['All lines', false, all.length]].map(([label, val, n]) => (
            <button key={label} type="button" aria-pressed={materialOnly === val} onClick={() => setMaterialOnly(val)}
              className={`text-xs font-semibold px-3 py-2 rounded-lg border ${materialOnly === val ? 'bg-slate-900 text-white border-slate-900' : 'bg-white text-slate-600 border-slate-200 hover:border-slate-300'}`}>
              {label} <span className="opacity-70">{n}</span>
            </button>
          ))}
        </div>
      </div>

      {rows.length === 0 ? (
        <p className="text-sm text-slate-600 border border-dashed border-slate-300 rounded-2xl p-6 text-center">No material variances this month.</p>
      ) : (
        <div className="border border-slate-200 rounded-2xl overflow-x-auto bg-white">
          <table className="w-full text-sm min-w-[1120px]">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wider text-slate-500 border-b border-slate-200 bg-slate-50/60">
                <th scope="col" className="px-4 py-2.5 font-semibold">Account</th>
                <th scope="col" className="px-3 py-2.5 font-semibold text-right">Actual</th>
                <th scope="col" className="px-3 py-2.5 font-semibold text-right">Budget</th>
                <th scope="col" className="px-3 py-2.5 font-semibold text-right">Prior month</th>
                <th scope="col" className="px-3 py-2.5 font-semibold text-right">vs Budget</th>
                <th scope="col" className="px-3 py-2.5 font-semibold w-[30%]">Why it moved</th>
                <th scope="col" className="px-3 py-2.5 font-semibold w-[16%]">Owner comment</th>
                <th scope="col" className="px-4 py-2.5 font-semibold">Review</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((v) => (
                <tr key={v.id} className="border-b border-slate-100 last:border-0 align-top">
                  <td className="px-4 py-3">
                    <div className="font-semibold text-slate-900">{v.account_name}</div>
                    <div className="text-xs text-slate-500">{v.reporting_line}</div>
                  </td>
                  {['actual', 'budget', 'prior'].map((k) => (
                    <td key={k} className="px-3 py-1.5 tabular-nums">
                      <CellButton align="right" selected={isSel(v.id, k)} label={`${v.account_name} ${k} ${fmtExact(v[k])}, show source`}
                        onClick={() => onSelect(v.id, k, numberSource(state, v, k))}>
                        <span className={k === 'actual' ? 'text-slate-900' : 'text-slate-600'}>{fmtExact(v[k])}</span>
                      </CellButton>
                    </td>
                  ))}
                  <td className="px-3 py-3 text-right tabular-nums whitespace-nowrap">
                    <span className={`font-bold ${!v.material ? 'text-slate-600' : v.favourable ? 'text-emerald-700' : 'text-rose-700'}`}>{fmtSigned(v.variance)}</span>
                    <div className="text-xs text-slate-500">{fmtPct(v.variance_pct)} {v.material ? (v.favourable ? 'favourable' : 'unfavourable') : ''}</div>
                  </td>
                  <td className="px-3 py-1.5">
                    {v.explanation ? (
                      <CellButton selected={isSel(v.id, 'why')} label={`${v.account_name} explanation, show source`}
                        onClick={() => onSelect(v.id, 'why', explanationSource(state, v))}>
                        <span className="flex gap-1.5 text-slate-700 leading-snug">
                          {v.explained_by === 'ai' && <span className="mt-1"><Sparkle /></span>}
                          <span>{v.explanation}</span>
                        </span>
                        <span className="flex gap-1.5 mt-1.5">
                          <Badge tone={v.explained_by === 'ai' ? 'bg-blue-50 text-blue-800' : 'bg-slate-100 text-slate-600'}>
                            {v.explained_by === 'ai' ? 'AI · checked' : 'Code'}
                          </Badge>
                          {v.nature && v.nature !== 'unclear' && <Badge>{v.nature}</Badge>}
                        </span>
                      </CellButton>
                    ) : <span className="block mt-1.5 text-slate-400">Below materiality</span>}
                  </td>
                  <td className="px-3 py-1.5">
                    <CommentCell v={v} editable={editable} onSave={(text) => onUpdate(v, { owner_comment: text })} />
                  </td>
                  <td className="px-4 py-2.5">
                    {v.status === 'approved' ? (
                      <div className="space-y-1">
                        <Badge tone="bg-emerald-50 text-emerald-800">Approved</Badge>
                        {v.approved_by && <div className="text-[11px] text-slate-500">{v.approved_by}</div>}
                        {editable && <button type="button" onClick={() => onUpdate(v, { status: 'draft' })} className="text-xs font-semibold text-slate-500 hover:text-slate-900">Undo</button>}
                      </div>
                    ) : v.material && editable ? (
                      <div className="space-y-1">
                        <button type="button" onClick={() => onUpdate(v, { status: 'approved' })} disabled={!!blocked}
                          title={blocked || 'Approve this line'}
                          className="text-xs font-semibold px-3 py-2 rounded-lg border border-slate-300 text-slate-800 hover:bg-slate-900 hover:text-white hover:border-slate-900 transition-colors disabled:text-slate-400 disabled:border-slate-200 disabled:hover:bg-transparent">
                          Approve
                        </button>
                        {v.evidence?.changed_since_approval && <div className="text-[11px] font-semibold text-amber-800">Numbers changed since approval</div>}
                      </div>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// --- bank reconciliation ----------------------------------------------------------

function BankTab({ state, onSelect, selected }) {
  const [showMatched, setShowMatched] = useState(false);
  const b = state.bank;
  const bankInput = state.inputs.bank;
  if (!b) return <p className="text-sm text-slate-600">No bank account was found in the ledger, so there's nothing to reconcile.</p>;
  const row = (label, value, strong) => (
    <div className={`flex justify-between gap-4 py-2 ${strong ? 'font-semibold text-slate-900 border-t border-slate-200' : 'text-slate-700'}`}>
      <span>{label}</span><span className="tabular-nums">{fmtExact(value)}</span>
    </div>
  );
  const matchSource = (m) => ({
    kind: 'match', title: `${m.ledger.txn_type} · ${m.ledger.counterparty || 'no counterparty'}`, value: m.ledger.amount,
    basis: [b.match_rule, `Cleared ${m.days_to_clear} day${m.days_to_clear === 1 ? '' : 's'} after the ledger date.`],
    refs: [
      { label: 'Ledger posting', detail: `${m.ledger.txn_date} · ${m.ledger.txn_type} · Txn ${m.ledger.txn_id}` },
      { label: 'Bank line', detail: `${m.bank.date} · ${m.bank.description} · ${m.bank.id}` },
      { label: 'Bank statement', detail: bankInput?.label },
    ],
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-col lg:flex-row gap-5 items-start">
        <section aria-labelledby="rec-h" className="w-full lg:w-[420px] shrink-0 border border-slate-200 rounded-2xl p-5 bg-white">
          <h2 id="rec-h" className="text-base font-semibold text-slate-900">{b.account_name} reconciliation</h2>
          <p className="text-xs text-slate-600 mt-0.5 mb-3">{monthLabel(state.period.month)} · books vs bank statement</p>
          <div className="text-sm divide-y divide-slate-100">
            {row('Balance per books', b.book_balance)}
            {row('Less: in books, not yet on statement', -b.outstanding_total)}
            {row('Add: on statement, not yet in books', b.not_in_books_total)}
            {row('Adjusted book balance', b.adjusted_book_balance, true)}
            {row('Balance per bank statement', b.bank_balance)}
            {row('Unexplained difference', b.unexplained_difference, true)}
          </div>
          <div className="mt-3">
            {b.reconciled
              ? <Badge tone="bg-emerald-50 text-emerald-800">Reconciled: every difference is explained</Badge>
              : <Badge tone="bg-rose-50 text-rose-800">Doesn't reconcile</Badge>}
          </div>
        </section>
        <section aria-labelledby="unm-h" className="flex-1 min-w-0 w-full space-y-4">
          <h2 id="unm-h" className="text-base font-semibold text-slate-900">Unmatched items</h2>
          {[['In the books, not on the statement', b.unmatched_ledger.map((p) => ({ key: p.txn_id, date: p.txn_date, label: `${p.txn_type} ${p.doc_number || ''} ${p.counterparty || ''}`, amount: p.amount }))],
            ['On the statement, not in the books', b.unmatched_bank.map((x) => ({ key: x.id, date: x.date, label: x.description, amount: x.amount }))]].map(([title, items]) => (
            <div key={title}>
              <h3 className="text-xs font-semibold text-slate-600 mb-1.5">{title}</h3>
              {items.length === 0 ? <p className="text-sm text-slate-500">None</p> : (
                <ul className="border border-slate-200 rounded-xl divide-y divide-slate-100 bg-white">
                  {items.map((it) => (
                    <li key={it.key} className="px-4 py-2.5 flex justify-between gap-3 text-sm">
                      <span><span className="text-slate-500 mr-2">{it.date}</span>{it.label}</span>
                      <span className="tabular-nums font-semibold">{fmtExact(it.amount)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ))}
          {bankInput && (
            <p className={`text-xs rounded-xl px-3.5 py-2.5 border ${bankInput.generated
              ? 'text-amber-900 bg-amber-50 border-amber-200' : 'text-slate-700 bg-slate-50 border-slate-200'}`}>
              {bankInput.label}. {(bankInput.notes || []).join(' ')}
            </p>
          )}
        </section>
      </div>

      <section>
        <button type="button" onClick={() => setShowMatched((s) => !s)} aria-expanded={showMatched}
          className="text-sm font-semibold text-slate-700 hover:text-slate-900">
          {showMatched ? '▾' : '▸'} {b.matched.length} matched postings
        </button>
        {showMatched && (
          <div className="mt-2 border border-slate-200 rounded-2xl overflow-x-auto bg-white">
            <table className="w-full text-sm min-w-[720px]">
              <thead>
                <tr className="text-left text-[11px] uppercase tracking-wider text-slate-500 border-b border-slate-200 bg-slate-50/60">
                  <th scope="col" className="px-4 py-2 font-semibold">Ledger</th>
                  <th scope="col" className="px-3 py-2 font-semibold">Bank</th>
                  <th scope="col" className="px-3 py-2 font-semibold text-right">Amount</th>
                  <th scope="col" className="px-4 py-2 font-semibold text-right">Days</th>
                </tr>
              </thead>
              <tbody>
                {b.matched.map((m) => (
                  <tr key={m.bank.id} className="border-b border-slate-100 last:border-0">
                    <td className="px-4 py-1.5">
                      <CellButton selected={selected?.id === m.bank.id} label={`Match ${m.bank.id}, show source`} onClick={() => onSelect(m.bank.id, 'match', matchSource(m))}>
                        <span className="text-slate-500 mr-2">{m.ledger.txn_date}</span>{m.ledger.txn_type} · {m.ledger.counterparty || '—'}
                      </CellButton>
                    </td>
                    <td className="px-3 py-2 text-slate-600"><span className="mr-2">{m.bank.date}</span>{m.bank.description}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{fmtExact(m.ledger.amount)}</td>
                    <td className="px-4 py-2 text-right tabular-nums text-slate-600">{m.days_to_clear}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

// --- exceptions ---------------------------------------------------------------------

function ExceptionRow({ e, editable, onSave }) {
  const [status, setStatus] = useState(e.status);
  const [note, setNote] = useState(e.note || '');
  const [err, setErr] = useState(null);
  const dirty = status !== e.status || note !== (e.note || '');
  useEffect(() => { setStatus(e.status); setNote(e.note || ''); }, [e.status, e.note]);
  return (
    <li className="p-4 space-y-2.5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-slate-900">{e.title}</p>
          <p className="text-xs text-slate-600 mt-0.5">{e.detail}</p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {e.amount != null && <span className="text-sm font-semibold tabular-nums">{fmtExact(e.amount)}</span>}
          <Badge tone={e.material ? 'bg-rose-50 text-rose-800' : 'bg-slate-100 text-slate-600'}>{e.material ? 'Material' : 'Below threshold'}</Badge>
          <Badge tone={e.status === 'open' ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}>{EXC_STATUS[e.status]}</Badge>
        </div>
      </div>
      {editable ? (
        <div className="flex flex-col sm:flex-row gap-2 sm:items-start">
          <label className="sr-only" htmlFor={`s-${e.id}`}>Status</label>
          <select id={`s-${e.id}`} value={status} onChange={(ev) => setStatus(ev.target.value)}
            className="text-sm border border-slate-300 rounded-lg px-2.5 py-2 bg-white">
            {Object.entries(EXC_STATUS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
          <label className="sr-only" htmlFor={`n-${e.id}`}>Note</label>
          <input id={`n-${e.id}`} value={note} onChange={(ev) => setNote(ev.target.value)} placeholder="Note: what it is and what happens next"
            className="flex-1 text-sm border border-slate-300 rounded-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500" />
          <button type="button" disabled={!dirty} onClick={async () => {
            setErr(null);
            try { await onSave(e, { status, note }); } catch (x) { setErr(x.message); }
          }} className="text-sm font-semibold px-3.5 py-2 rounded-lg bg-slate-900 text-white disabled:bg-slate-200 disabled:text-slate-500">Save</button>
        </div>
      ) : e.note && <p className="text-sm text-slate-700">{e.note}</p>}
      {err && <p role="alert" className="text-xs text-rose-700">{err}</p>}
      {e.decided_by && <p className="text-[11px] text-slate-500">{EXC_STATUS[e.status]} by {e.decided_by} · {fmtWhen(e.decided_at)}</p>}
    </li>
  );
}

// --- side by side with the team's signed-off close ---------------------------------------

const COMPARE_TONE = {
  agrees: ['bg-emerald-50 text-emerald-800', 'Agrees'],
  differs: ['bg-rose-50 text-rose-800', 'Differs'],
  only_team: ['bg-amber-50 text-amber-900', 'Only in yours'],
  only_sidwell: ['bg-amber-50 text-amber-900', 'Not in yours'],
};

function ComparisonTab({ comparison }) {
  const [onlyDiff, setOnlyDiff] = useState(true);
  const s = comparison.summary;
  const rows = onlyDiff ? comparison.rows.filter((r) => r.status !== 'agrees' || r.material) : comparison.rows;
  return (
    <section aria-labelledby="cmp-h" className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="cmp-h" className="text-base font-semibold text-slate-900">Side by side with your signed-off close</h2>
          <p className="text-xs text-slate-600 mt-0.5">
            {s.agree} of {s.compared} accounts agree to within $1. {s.differ} differ.
            {s.material_without_team_comment ? ` ${s.material_without_team_comment} material line${s.material_without_team_comment === 1 ? '' : 's'} Sidwell explained had no commentary in yours.` : ''}
            {' '}From {comparison.label?.replace('Signed-off close: ', '')}.
          </p>
        </div>
        <div role="group" aria-label="Filter rows" className="flex gap-1.5">
          {[['Differences and material', true], ['All accounts', false]].map(([label, val]) => (
            <button key={label} type="button" aria-pressed={onlyDiff === val} onClick={() => setOnlyDiff(val)}
              className={`text-xs font-semibold px-3 py-2 rounded-lg border ${onlyDiff === val ? 'bg-slate-900 text-white border-slate-900' : 'bg-white text-slate-600 border-slate-200'}`}>
              {label}
            </button>
          ))}
        </div>
      </div>
      <div className="border border-slate-200 rounded-2xl overflow-x-auto bg-white">
        <table className="w-full text-sm min-w-[980px]">
          <thead>
            <tr className="text-left text-[11px] uppercase tracking-wider text-slate-500 border-b border-slate-200 bg-slate-50/60">
              <th scope="col" className="px-4 py-2.5 font-semibold">Account</th>
              <th scope="col" className="px-3 py-2.5 font-semibold text-right">Sidwell</th>
              <th scope="col" className="px-3 py-2.5 font-semibold text-right">Yours</th>
              <th scope="col" className="px-3 py-2.5 font-semibold text-right">Difference</th>
              <th scope="col" className="px-3 py-2.5 font-semibold w-[28%]">Sidwell's explanation</th>
              <th scope="col" className="px-4 py-2.5 font-semibold w-[24%]">Your commentary</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const [tone, label] = COMPARE_TONE[r.status];
              return (
                <tr key={r.account_id} className="border-b border-slate-100 last:border-0 align-top">
                  <td className="px-4 py-2.5">
                    <div className="font-semibold text-slate-900">{r.account_name}</div>
                    <div className="flex gap-1.5 mt-1"><Badge tone={tone}>{label}</Badge>{r.material && <Badge>Material</Badge>}</div>
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{fmtExact(r.sidwell_actual)}</td>
                  <td className="px-3 py-2.5 text-right tabular-nums">{r.team_actual == null ? '—' : fmtExact(r.team_actual)}</td>
                  <td className={`px-3 py-2.5 text-right tabular-nums font-semibold ${r.status === 'differs' ? 'text-rose-700' : 'text-slate-500'}`}>
                    {r.difference == null ? '—' : fmtSigned(r.difference)}
                  </td>
                  <td className="px-3 py-2.5 text-slate-700 leading-snug">{r.sidwell_explanation || <span className="text-slate-400">Below materiality</span>}</td>
                  <td className="px-4 py-2.5 text-slate-700 leading-snug">{r.team_comment || <span className="text-slate-400">—</span>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

// --- separation of duties -------------------------------------------------------------------

function ApprovalNotice({ state, onPolicyChanged }) {
  const [editing, setEditing] = useState(false);
  const [reason, setReason] = useState('');
  const [error, setError] = useState(null);
  const viewer = state.viewer || {};
  const policy = state.policy || {};
  const isOwner = viewer.role === 'owner';
  const save = async (on) => {
    setError(null);
    try {
      await apiFetch(API_ENDPOINTS.closePolicy, { method: 'PATCH', body: { require_separate_approver: on, reason: on ? null : reason } });
      setEditing(false); setReason('');
      onPolicyChanged();
    } catch (e) { setError(e.message); }
  };
  if (!policy.require_separate_approver) {
    return (
      <p className="text-xs text-slate-600">
        <Badge tone="bg-amber-50 text-amber-900">Approval separation off</Badge>{' '}
        {policy.reason}{policy.updated_by ? ` (${policy.updated_by})` : ''}. Shown in the evidence pack.
        {isOwner && <button type="button" onClick={() => save(true)} className="ml-2 font-semibold text-blue-700 hover:text-blue-900">Turn back on</button>}
      </p>
    );
  }
  if (!viewer.approval_blocked || state.period.status !== 'open') return null;
  return (
    <div role="status" className="px-4 py-3 rounded-xl border border-slate-200 bg-slate-50 text-sm text-slate-800 space-y-2">
      <p><strong>You ran this close, so a colleague approves it.</strong> Separation of duties: whoever prepares the numbers can't sign them off.</p>
      {isOwner && !editing && (
        <button type="button" onClick={() => setEditing(true)} className="text-xs font-semibold text-blue-700 hover:text-blue-900">
          One-person finance team? Turn this off
        </button>
      )}
      {isOwner && editing && (
        <div className="flex flex-col sm:flex-row gap-2">
          <label className="sr-only" htmlFor="sod-reason">Why</label>
          <input id="sod-reason" value={reason} onChange={(e) => setReason(e.target.value)}
            placeholder="Why, for the auditors (e.g. one-person team until the controller starts in January)"
            className="flex-1 text-sm border border-slate-300 rounded-lg px-3 py-2" />
          <button type="button" disabled={reason.trim().length < 10} onClick={() => save(false)}
            className="text-sm font-semibold px-3.5 py-2 rounded-lg bg-slate-900 text-white disabled:bg-slate-300">Turn off</button>
          <button type="button" onClick={() => setEditing(false)} className="text-sm font-semibold px-3 py-2 rounded-lg text-slate-600 hover:bg-slate-100">Cancel</button>
        </div>
      )}
      {error && <p role="alert" className="text-xs text-rose-700">{error}</p>}
    </div>
  );
}

// --- the workspace ------------------------------------------------------------------------

/**
 * Month-end close: pick a ledger and a month, run the close, then review
 * tie-outs, the bank reconciliation, exceptions and explained variances,
 * and approve. Everything on screen comes from the close API.
 */
export default function CloseWorkspace({ workflowTitle, onBackToWorkflows, onOpenConnectors }) {
  const [sources, setSources] = useState(null);
  const [sourceId, setSourceId] = useState(null);
  const [month, setMonth] = useState(lastFullMonth());
  const [state, setState] = useState(null);
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  // The run being watched, exactly as GET /api/close/runs/{id} returned it.
  const [runProgress, setRunProgress] = useState(null);
  const pollingRef = useRef(false);
  const [error, setError] = useState(null);
  const [tab, setTab] = useState('variances');
  const [selected, setSelected] = useState(null);
  const [adding, setAdding] = useState(false);

  const loadSources = useCallback((pick) => apiFetch(API_ENDPOINTS.closeSources)
    .then((rows) => { setSources(rows); if (rows.length) setSourceId(pick || rows[0].id); })
    .catch((e) => { setSources([]); setError(e.message); }), []);
  useEffect(() => { loadSources(); }, [loadSources]);
  const ledgerReady = (id) => { setAdding(false); loadSources(id); };

  useEffect(() => {
    if (!sourceId || !/^\d{4}-\d{2}$/.test(month)) return;
    setLoading(true); setError(null); setSelected(null);
    apiFetch(API_ENDPOINTS.closePeriods, { method: 'POST', body: { data_source_id: sourceId, month } })
      .then(setState).catch((e) => setError(e.message)).finally(() => setLoading(false));
  }, [sourceId, month]);

  const act = useCallback(async (fn) => {
    setError(null);
    try { await fn(); } catch (e) { setError(e.message); throw e; }
  }, []);

  const run = () => act(async () => {
    setRunning(true); setSelected(null); setRunProgress(null);
    try {
      let started;
      try {
        started = await apiFetch(API_ENDPOINTS.closeRunAsync(state.period.id), { method: 'POST' });
      } catch (e) {
        // Only when the endpoint itself is missing (an older backend) does this
        // fall back to running the close synchronously. A 409 -- an approved
        // period -- is a real answer and must surface, not be retried.
        if (e.status !== 404 && e.status !== 405) throw e;
        setState(await apiFetch(API_ENDPOINTS.closeRun(state.period.id), { method: 'POST' }));
        return;
      }
      setRunProgress(started);
      const final = await watchRun(started.run_id);
      // Either way the period is re-read: on success for the new numbers, on
      // failure so the existing banner can show the run's error.
      setState(await apiFetch(API_ENDPOINTS.closePeriod(state.period.id)));
      if (final && final.status === 'succeeded') setRunProgress(null);
    } finally {
      setRunning(false);
    }
  }).catch(() => {}); // error already shown via setError; don't let it surface as an uncaught rejection
  /** Poll one run until it stops running, keeping the phase list on screen. */
  const watchRun = useCallback(async (runId) => {
    pollingRef.current = true;
    try {
      for (;;) {
        const s = await apiFetch(API_ENDPOINTS.closeRunState(runId));
        if (!pollingRef.current) return s;
        setRunProgress(s);
        if (s.status !== 'running') return s;
        await new Promise((r) => setTimeout(r, RUN_POLL_MS));
      }
    } finally {
      pollingRef.current = false;
    }
  }, []);
  // Stop polling if the workspace goes away mid-run.
  useEffect(() => () => { pollingRef.current = false; }, []);
  const refresh = async () => setState(await apiFetch(API_ENDPOINTS.closePeriod(state.period.id)));
  const updateVariance = (v, body) => act(async () => { await apiFetch(API_ENDPOINTS.closeVariance(v.id), { method: 'PATCH', body }); await refresh(); });
  const updateException = async (e, body) => {
    await apiFetch(API_ENDPOINTS.closeException(e.id), { method: 'PATCH', body });
    await refresh();
  };
  const approve = () => act(async () => setState(await apiFetch(API_ENDPOINTS.closeApprove(state.period.id), { method: 'POST' })));
  const reopen = () => act(async () => setState(await apiFetch(API_ENDPOINTS.closeReopen(state.period.id), { method: 'POST' })));
  const download = () => act(() => apiDownload(API_ENDPOINTS.closeEvidence(state.period.id), undefined, `sidwell-close-${month}-evidence.xlsx`));

  const onSelect = (id, key, source) =>
    setSelected((cur) => (cur && cur.id === id && cur.key === key ? null : { id, key, source }));
  const closePanel = useCallback(() => setSelected(null), []);

  const hasRun = state?.last_good_run_id != null;
  const editable = state?.period.status === 'open';
  const openExceptions = useMemo(() => (state?.exceptions || []).filter((e) => e.status === 'open'), [state]);
  const failedChecks = (state?.tie_outs || []).filter((c) => c.status === 'fail');

  const TABS = [
    { id: 'variances', label: 'Variances', count: (state?.variances || []).filter((v) => v.material).length },
    { id: 'bank', label: 'Bank reconciliation', count: state?.bank ? state.bank.unmatched_ledger.length + state.bank.unmatched_bank.length : null },
    { id: 'exceptions', label: 'Exceptions', count: openExceptions.length },
    { id: 'tieouts', label: 'Tie-outs', count: failedChecks.length || null },
    ...(state?.comparison ? [{ id: 'compare', label: 'Side by side', count: state.comparison.summary.differ || null }] : []),
    { id: 'activity', label: 'Activity' },
  ];
  const source = (sources || []).find((s) => s.id === sourceId);

  // No ledger yet, or adding another.
  if ((sources && sources.length === 0) || adding) {
    return (
      <div className="flex-1 overflow-y-auto bg-white">
        <div className="max-w-4xl mx-auto px-6 py-12 md:py-16 space-y-6">
          <div className="space-y-2">
            <h1 className="text-2xl font-bold text-slate-900">{adding ? 'Add a ledger' : 'Month-end close'}</h1>
            <p className="text-sm text-slate-600 max-w-2xl">
              Bring in the ledger to close. Uploading your ERP's exports works for any system and is the quickest way to
              try Sidwell on a month you've already closed, side by side with your team's numbers.
            </p>
          </div>
          <LedgerSetup onReady={ledgerReady} onOpenConnectors={onOpenConnectors} onCancel={adding ? () => setAdding(false) : null} />
          {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 flex min-w-0 h-full overflow-hidden bg-white">
      <div className="flex-1 min-w-0 overflow-y-auto">
        <div className="px-4 md:px-8 py-6 md:py-8 space-y-6 max-w-[1400px] pt-14 md:pt-8">
          {/* Header */}
          <header className="flex flex-wrap items-end justify-between gap-4">
            <div className="space-y-2 min-w-0">
              {onBackToWorkflows && (
                <button type="button" onClick={onBackToWorkflows} className="text-xs font-semibold text-slate-500 hover:text-slate-900">
                  ← Workflows{workflowTitle ? ` / ${workflowTitle}` : ''}
                </button>
              )}
              <div className="flex flex-wrap items-center gap-2.5">
                <h1 className="text-2xl md:text-3xl font-bold text-slate-900 tracking-tight">{monthLabel(month)} close</h1>
                {state && (state.period.status === 'approved'
                  ? <Badge tone="bg-emerald-600 text-white">Approved</Badge>
                  : hasRun ? <Badge tone="bg-slate-900 text-white">In review</Badge> : <Badge>Not run yet</Badge>)}
              </div>
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <label className="sr-only" htmlFor="close-source">Ledger</label>
                <select id="close-source" value={sourceId || ''} onChange={(e) => setSourceId(Number(e.target.value))}
                  className="border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white">
                  {(sources || []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </select>
                <label className="sr-only" htmlFor="close-month">Month</label>
                <input id="close-month" type="month" value={month} onChange={(e) => setMonth(e.target.value)}
                  className="border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white" />
                <button type="button" onClick={() => setAdding(true)} className="text-xs font-semibold text-blue-700 hover:text-blue-900">Add a ledger</button>
                {state?.run?.finished_at && <span className="text-xs text-slate-500">Last run {fmtWhen(state.run.finished_at)}{state.run.by ? ` by ${state.run.by}` : ''}</span>}
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              {hasRun && (
                <button type="button" onClick={download} className="text-sm font-semibold px-4 py-2.5 rounded-xl border border-slate-300 text-slate-800 hover:bg-slate-50">
                  Evidence pack
                </button>
              )}
              {state?.period.status === 'approved' ? (
                <button type="button" onClick={reopen} className="text-sm font-semibold px-4 py-2.5 rounded-xl border border-slate-300 text-slate-800 hover:bg-slate-50">Reopen</button>
              ) : (
                <>
                  {hasRun && (
                    <button type="button" onClick={approve} disabled={state.blockers.length > 0}
                      title={state.blockers.join(' ') || 'Approve the close'}
                      className="text-sm font-semibold px-4 py-2.5 rounded-xl border border-emerald-600 text-emerald-700 hover:bg-emerald-50 disabled:border-slate-200 disabled:text-slate-400 disabled:hover:bg-transparent">
                      Approve close
                    </button>
                  )}
                  <button type="button" onClick={run} disabled={!state || running}
                    className="text-sm font-semibold px-4 py-2.5 rounded-xl bg-slate-900 text-white hover:bg-slate-700 disabled:bg-slate-300">
                    {running ? 'Running…' : hasRun ? 'Re-run close' : 'Run close'}
                  </button>
                </>
              )}
            </div>
          </header>

          {error && <div role="alert" className="px-4 py-3 rounded-xl border border-rose-200 bg-rose-50 text-sm text-rose-900">{error}</div>}
          {state?.run?.status === 'failed' && (
            <div role="alert" className="px-4 py-3 rounded-xl border border-rose-200 bg-rose-50 text-sm text-rose-900">
              <strong>The last run failed.</strong> {state.run.error}
            </div>
          )}
          {running && (
            runProgress ? (
              <CloseRunProgress progress={runProgress.progress} status={runProgress.status}
                error={runProgress.error} />
            ) : (
              <div role="status" className="px-4 py-3 rounded-xl border border-blue-200 bg-blue-50 text-sm text-blue-900">
                Starting the close…
              </div>
            )
          )}
          {loading && !state && <p className="text-sm text-slate-500">Loading…</p>}

          {state && !running && source?.kind === 'ledger_file' && (
            <LedgerFilesPanel sourceId={source.id} month={state.period.month} editable={state.period.status === 'open'} />
          )}

          {state && !running && (
            <InputsPanel
              state={state}
              editable={state.period.status === 'open'}
              onError={setError}
              onChanged={(next, { rerun }) => { setState(next); if (rerun) run().catch(() => {}); }}
            />
          )}

          {state && !hasRun && !running && (
            <section className="border border-slate-200 rounded-2xl p-6 bg-slate-50/60">
              <h2 className="text-base font-semibold text-slate-900">What "Run close" does</h2>
              {/* Same list, same order, same words as the live checklist and as
                  CLOSE_PHASES in app/close/engine.py. */}
              <ol className="mt-3 grid grid-cols-1 md:grid-cols-5 gap-3 text-sm">
                {CLOSE_PHASES.map(({ key, name, what }, i) => (
                  <li key={key} className="bg-white border border-slate-200 rounded-xl p-3">
                    <p className="font-semibold text-slate-900">{i + 1}. {name}</p>
                    <p className="text-xs text-slate-600 mt-1 leading-relaxed">{what}</p>
                  </li>
                ))}
              </ol>
            </section>
          )}

          {state && hasRun && (
            <>
              <ol aria-label="Close steps" className="grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-5 gap-2.5">
                {state.steps.map((s, i) => (
                  <li key={s.id} className="border border-slate-200 rounded-xl p-3 bg-white flex flex-col gap-1 min-w-0">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11px] font-semibold text-slate-500">{i + 1}. {s.name}</span>
                      <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded-full ${STEP_TONE[s.state]}`}>{STEP_LABEL[s.state]}</span>
                    </div>
                    <span className="text-sm text-slate-900 leading-snug">{s.detail}</span>
                    <span className="text-[11px] text-slate-500">{s.meta}</span>
                  </li>
                ))}
              </ol>

              <ApprovalNotice state={state} onPolicyChanged={refresh} />

              {state.period.status !== 'approved' && state.blockers.length > 0 && (
                <div role="status" className="px-4 py-3 rounded-xl border border-amber-200 bg-amber-50 text-sm text-amber-900">
                  <strong>Before you can approve:</strong> {state.blockers.join(' ')}
                </div>
              )}

              <div role="tablist" aria-label="Close" className="flex gap-1 border-b border-slate-200 overflow-x-auto">
                {TABS.map((t) => (
                  <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} onClick={() => { setTab(t.id); setSelected(null); }}
                    className={`px-3.5 py-2.5 text-sm font-semibold border-b-2 -mb-px whitespace-nowrap transition-colors ${
                      tab === t.id ? 'border-slate-900 text-slate-900' : 'border-transparent text-slate-500 hover:text-slate-800'}`}>
                    {t.label}{t.count ? <span className="ml-1.5 text-xs font-medium text-slate-500">{t.count}</span> : null}
                  </button>
                ))}
              </div>

              <div role="tabpanel">
                {tab === 'variances' && (
                  <VarianceTable state={state} selected={selected} onSelect={onSelect} onUpdate={updateVariance} editable={editable} />
                )}
                {tab === 'bank' && <BankTab state={state} onSelect={onSelect} selected={selected} />}
                {tab === 'exceptions' && (
                  state.exceptions.length === 0 ? <p className="text-sm text-slate-600">No exceptions: everything ties and matches.</p> : (
                    <ul className="border border-slate-200 rounded-2xl divide-y divide-slate-100 bg-white">
                      {[...state.exceptions].sort((a, b) => (b.material - a.material) || ((a.status === 'open') ? -1 : 1)).map((e) => (
                        <ExceptionRow key={e.id} e={e} editable={editable} onSave={updateException} />
                      ))}
                    </ul>
                  )
                )}
                {tab === 'tieouts' && (
                  <ul className="space-y-2.5">
                    {state.tie_outs.map((c) => (
                      <li key={c.id} className="border border-slate-200 rounded-2xl p-4 bg-white">
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div className="min-w-0">
                            <p className="text-sm font-semibold text-slate-900">{c.name}</p>
                            <p className="text-xs text-slate-600 mt-0.5">{c.detail}</p>
                            <p className="text-[11px] text-slate-500 mt-1">Sources: {c.sources.join(', ')}</p>
                            {c.note && <p className="text-xs text-slate-600 mt-1.5 bg-slate-50 rounded-lg px-2.5 py-1.5">{c.note}</p>}
                          </div>
                          <Badge tone={c.status === 'pass' ? 'bg-emerald-50 text-emerald-800' : c.status === 'info' ? 'bg-slate-100 text-slate-600' : 'bg-rose-50 text-rose-800'}>
                            {c.status === 'pass' ? 'Ties' : c.status === 'info' ? 'Not independent' : 'Break'}
                          </Badge>
                        </div>
                        <dl className="mt-3 grid grid-cols-3 gap-2 text-sm max-w-md">
                          {[['Expected', c.expected], ['Actual', c.actual], ['Difference', c.difference]].map(([l, val]) => (
                            <div key={l}><dt className="text-[11px] text-slate-500">{l}</dt><dd className="tabular-nums font-semibold">{c.id === 'mapping_complete' ? val : fmtExact(val)}</dd></div>
                          ))}
                        </dl>
                        {c.breaks.length > 0 && (
                          <ul className="mt-2 text-xs text-rose-800 list-disc pl-4">
                            {c.breaks.map((b, i) => <li key={i}>{b.account_name}{b.difference != null ? `: difference ${fmtExact(b.difference)}` : ''}</li>)}
                          </ul>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
                {tab === 'compare' && state.comparison && <ComparisonTab comparison={state.comparison} />}
                {tab === 'activity' && (
                  <ul className="border border-slate-200 rounded-2xl divide-y divide-slate-100 bg-white">
                    {state.activity.map((a, i) => (
                      <li key={i} className="px-4 py-2.5 text-sm flex flex-wrap justify-between gap-2">
                        <span className="text-slate-800">{a.summary}</span>
                        <span className="text-xs text-slate-500">{a.by ? `${a.by} · ` : ''}{fmtWhen(a.at)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </>
          )}
        </div>
      </div>

      {selected && <SourcePanel source={selected.source} onClose={closePanel} />}
    </div>
  );
}
