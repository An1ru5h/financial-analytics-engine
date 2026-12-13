import React, { useMemo, useState } from 'react';
import { aud, audSigned, Badge, Button, Card, monthName, Stat, StatusBadge, StepHeader, useNames } from './ui';

const FIGURES = ['Revenue', 'COGS', 'Gross margin', 'Operating expenses', 'Net profit', 'Closing cash'];

const ACTION_TONES = { open: 'slate', investigating: 'amber', explained: 'green', needs_adjustment: 'red' };
const DEFAULT_STATUSES = [
  { id: 'open', label: 'Open' }, { id: 'investigating', label: 'Investigating' },
  { id: 'explained', label: 'Explained' }, { id: 'needs_adjustment', label: 'Needs adjustment' },
];

// What the reviewer did about a flag or a figure that doesn't match. Saved to
// the audit log (and its hash chain) with who, when and the note.
export function ActionControl({ kind, itemId, action, statuses, busy, onSave, label }) {
  const n = useNames();
  const list = statuses && statuses.length ? statuses : DEFAULT_STATUSES;
  const current = action?.status || 'open';
  const [status, setStatus] = useState(current);
  const [note, setNote] = useState('');
  const [editing, setEditing] = useState(false);
  const changed = status !== current || note.trim() !== '';
  const save = async () => {
    await onSave(kind, itemId, status, note);
    setNote('');
    setEditing(false);
  };
  return (
    <div className="mt-3 rounded-xl border border-slate-200 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">{label || 'What was done'}</span>
        <Badge tone={ACTION_TONES[current]}>{action?.label || 'Open'}</Badge>
        {action && <span className="text-[11px] text-slate-500">by {action.by} · {action.at.replace('T', ' ').replace('+00:00', ' UTC')}</span>}
        {!editing && <Button variant="link" className="!text-xs ml-auto" onClick={() => setEditing(true)}>Record what you did</Button>}
      </div>
      {action?.note && <p className="text-xs text-slate-700 mt-1">Note: {n(action.note)}</p>}
      {editing && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"
            className="border border-slate-300 rounded-lg px-2 py-1.5 text-sm">
            {list.map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}
          </select>
          <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} aria-label="Note"
            placeholder="What you did or found (optional)"
            className="flex-1 min-w-[180px] border border-slate-300 rounded-lg px-3 py-1.5 text-sm" />
          <Button className="!py-1.5" onClick={save} disabled={busy || !changed}>Save to audit log</Button>
          <Button variant="secondary" className="!py-1.5" onClick={() => { setEditing(false); setStatus(current); setNote(''); }}>Cancel</Button>
        </div>
      )}
    </div>
  );
}

export function TieOutStep({ session, busy, onOpenSource, onSetAction, onNext }) {
  const n = useNames();
  const r = session.results;
  const tabs = r.multi_entity ? [...r.entities, 'Group'] : r.entities;
  const [entity, setEntity] = useState(tabs[0]);
  const cells = useMemo(() => {
    const m = {};
    r.tieout.forEach((t) => { m[`${t.entity}|${t.month}|${t.figure}`] = t; });
    return m;
  }, [r.tieout]);
  const c = r.tieout_counts;
  const mismatchesByEntity = (e) => r.tieout.filter((t) => t.entity === e && t.status === 'mismatch').length;

  const open = (t) => onOpenSource({
    kind: 'tieout',
    title: `${t.entity} · ${t.figure} · ${monthName(t.month)}`,
    value: t.calculated,
    text: t.status === 'not_reported' ? 'Not in the reported figures, so not compared.'
      : `Reported ${aud(t.reported)}; Sidwell calculated ${aud(t.calculated)} from the ledger; difference ${audSigned(t.difference)}.`,
    note: t.explained_by ? `Confirmed: ${t.explained_by.text}` : null,
    basis: t.entity === 'Group'
      ? ['Sum of the entities’ calculated figures.']
      : [t.figure === 'Closing cash' ? 'Cumulative bank-account postings up to month end.' : `Ledger postings in ${t.figure === 'Gross margin' ? 'revenue and COGS' : t.figure === 'Net profit' ? 'revenue, COGS and operating expense' : t.figure.toLowerCase()} accounts for the month.`],
    txn_ids: t.explained_by ? t.explained_by.txn_ids.concat(t.txn_ids) : t.txn_ids,
    cited: t.explained_by ? t.explained_by.txn_ids : [],
  });

  return (
    <div>
      <StepHeader number={4} title="Your numbers, reproduced">
        Sidwell recalculated each headline figure from the general ledger, per entity and per month, and set it beside
        what was reported. Click any figure to see the transactions behind it.
      </StepHeader>
      <Card className="grid grid-cols-3 divide-x divide-slate-100 mb-5">
        <Stat label="Figures compared" value={c.compared} />
        <Stat label="Match" value={c.matched} tone="green" />
        <Stat label="Don’t match" value={c.mismatched} tone={c.mismatched ? 'red' : 'green'} />
      </Card>

      {tabs.length > 1 && (
        <div className="flex flex-wrap gap-1.5 mb-3" role="tablist">
          {tabs.map((e) => (
            <button key={e} type="button" role="tab" aria-selected={entity === e} onClick={() => setEntity(e)}
              className={`px-3 py-1.5 rounded-lg text-sm font-semibold ${entity === e ? 'bg-slate-900 text-white' : 'bg-white border border-slate-200 text-slate-700 hover:bg-slate-50'}`}>
              {e}{mismatchesByEntity(e) ? <span className="ml-1.5 text-rose-400">●</span> : null}
            </button>
          ))}
        </div>
      )}

      <div className="overflow-x-auto border border-slate-200 rounded-2xl bg-white">
        <table className="min-w-full text-sm">
          <thead className="bg-slate-50 text-left text-slate-500">
            <tr>
              <th className="px-4 py-2.5 font-semibold">Figure</th>
              {r.months.map((m) => <th key={m} className="px-4 py-2.5 font-semibold text-right">{monthName(m)}</th>)}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {FIGURES.map((f) => (
              <tr key={f}>
                <td className="px-4 py-3 font-medium text-slate-900 whitespace-nowrap">{f}</td>
                {r.months.map((m) => {
                  const t = cells[`${entity}|${m}|${f}`];
                  if (!t) return <td key={m} />;
                  const bad = t.status === 'mismatch';
                  return (
                    <td key={m} className={`px-2 py-1.5 text-right align-top ${bad ? 'bg-rose-50/60' : ''}`}>
                      <button type="button" onClick={() => open(t)}
                        className="w-full text-right rounded-lg px-2 py-1.5 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-200">
                        <span className="block text-[11px] text-slate-500 tabular-nums">Reported {t.reported == null ? '—' : aud(t.reported, { cents: false })}</span>
                        <span className="block font-semibold text-slate-900 tabular-nums">{aud(t.calculated, { cents: false })}</span>
                        <span className="block mt-0.5">
                          {t.status === 'match' && <Badge tone="green">Match</Badge>}
                          {t.status === 'not_reported' && <Badge>Not reported</Badge>}
                          {bad && <Badge tone="red">{audSigned(t.difference)}</Badge>}
                        </span>
                        {bad && t.explained_by && (
                          <span className="block text-[11px] text-rose-900 mt-1 text-left leading-snug">Rule {t.explained_by.letter}: {n(t.explained_by.rule)}</span>
                        )}
                      </button>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {onSetAction && r.tieout.some((t) => t.status === 'mismatch') && (
        <div className="mt-6">
          <h3 className="text-sm font-semibold text-slate-900">Figures that don’t match: what was done</h3>
          <p className="text-xs text-slate-500 mt-0.5 mb-2">Record the status of each one and a note. Every change goes into the audit log.</p>
          <div className="space-y-2">
            {r.tieout.filter((t) => t.status === 'mismatch').map((t) => {
              const tid = `${t.entity}|${t.month}|${t.figure}`;
              return (
                <Card key={tid} className="p-3.5">
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <button type="button" className="text-sm font-semibold text-slate-900 hover:underline text-left" onClick={() => open(t)}>
                      {t.entity} · {t.figure} · {monthName(t.month)}
                    </button>
                    <span className="text-sm tabular-nums">Reported {aud(t.reported)}, ledger {aud(t.calculated)} <Badge tone="red">{audSigned(t.difference)}</Badge></span>
                  </div>
                  {t.explained_by && <p className="text-xs text-slate-600 mt-1">{n(t.explained_by.text)}</p>}
                  <ActionControl key={`${tid}-${t.action?.at || ''}`} kind="tieout" itemId={tid} action={t.action}
                    statuses={session.action_statuses} busy={busy} onSave={onSetAction} />
                </Card>
              );
            })}
          </div>
        </div>
      )}
      <div className="mt-5"><Button onClick={onNext}>See what didn’t tie</Button></div>
    </div>
  );
}

const RULE_TONES = { A: 'amber', B: 'red', C: 'blue', D: 'red' };

// The settings in force when this flag was raised, as recorded with it; older
// results without that snapshot fall back to the current settings.
function flagSettings(f, rules) {
  if (f.why?.settings) return f.why.settings;
  const rule = rules.find((x) => x.id === f.rule_id);
  return rule ? Object.entries(rule.params).map(([key, p]) => ({ key, label: p.label, value: p.value })) : [];
}

function WhyPanel({ f, settings, onEditRule }) {
  const n = useNames();
  const checks = f.why?.checks || [];
  return (
    <div className="mt-3 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-sm">
      <p className="font-semibold text-slate-900">Why this was flagged</p>
      {f.why?.rule?.description && <p className="text-xs text-slate-600 mt-0.5">Rule {f.letter}, {f.why.rule.name}: {f.why.rule.description}</p>}
      {checks.length > 0 && (
        <ol className="mt-2 space-y-1 list-decimal pl-5 text-slate-800">
          {checks.map((c, i) => <li key={i} className="leading-snug">{n(c)}</li>)}
        </ol>
      )}
      <p className="mt-3 text-[11px] font-semibold uppercase tracking-wider text-slate-500">Settings used in this run</p>
      <ul className="mt-1 flex flex-wrap gap-1.5">
        {settings.map((p) => <li key={p.key}><Badge>{p.label}: {p.value}</Badge></li>)}
      </ul>
      {onEditRule && (
        <Button variant="link" className="mt-2 !text-xs" onClick={() => onEditRule(f.rule_id)}>Edit this rule and re-run</Button>
      )}
    </div>
  );
}

export function ExceptionsStep({ session, busy, onOpenSource, onEditRule, onSetAction, onNext }) {
  const n = useNames();
  const r = session.results;
  const flags = r.exceptions;
  const rules = session.rules.filter((x) => 'ABCD'.includes(x.letter));
  const [openWhy, setOpenWhy] = useState({});
  const open = (f) => onOpenSource({
    kind: 'flag',
    title: f.title,
    value: f.amount,
    text: f.detail,
    basis: [`Rule ${f.letter}: ${f.rule}`, ...(f.why?.checks || []),
      ...flagSettings(f, session.rules).map((p) => `${p.label}: ${p.value} (setting used in this run)`)],
    txn_ids: f.txn_ids, bank_ids: f.bank_ids, cited: f.txn_ids,
  });
  return (
    <div>
      <StepHeader number={5} title="What didn’t tie">
        Each rule runs over every transaction and every flag links to the exact lines behind it. Record what you did
        about each flag; it goes into the audit log. Change a rule’s settings in the audit step and re-run to see the
        result move.
      </StepHeader>
      <div className="grid md:grid-cols-4 gap-3 mb-5">
        {rules.map((rule) => (
          <Card key={rule.id} className="p-3.5">
            <div className="flex items-center gap-2">
              <Badge tone={RULE_TONES[rule.letter]}>{rule.letter}</Badge>
              <p className="text-sm font-semibold text-slate-900">{rule.name}</p>
            </div>
            <p className="text-2xl font-bold tabular-nums mt-2">{r.exception_counts.by_rule[rule.id] || 0}</p>
          </Card>
        ))}
      </div>

      <div className="space-y-3">
        {flags.length === 0 && <Card className="p-5 text-sm text-slate-600">No exceptions with the current rule settings.</Card>}
        {flags.map((f) => (
          <Card key={f.id} className="p-4">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={RULE_TONES[f.letter]}>Rule {f.letter}</Badge>
                  <span className="text-xs text-slate-500">{f.entity} · {monthName(f.month)}</span>
                  {f.severity === 'timing' && <Badge>Probably timing</Badge>}
                </div>
                <p className="text-sm font-semibold text-slate-900 mt-1.5">{n(f.title)}</p>
                <p className="text-sm text-slate-600 mt-1 leading-relaxed">{n(f.detail)}</p>
                <Button variant="link" className="mt-1 !text-xs" aria-expanded={Boolean(openWhy[f.id])}
                  onClick={() => setOpenWhy((o) => ({ ...o, [f.id]: !o[f.id] }))}>
                  {openWhy[f.id] ? 'Hide why' : 'Why this was flagged'}
                </Button>
              </div>
              <div className="text-right shrink-0">
                <p className="text-lg font-bold tabular-nums">{aud(f.amount)}</p>
                <Button variant="link" onClick={() => open(f)}>
                  {f.txn_ids.length + f.bank_ids.length} linked {f.txn_ids.length + f.bank_ids.length === 1 ? 'transaction' : 'transactions'}
                </Button>
              </div>
            </div>
            {openWhy[f.id] && <WhyPanel f={f} settings={flagSettings(f, session.rules)} onEditRule={onEditRule} />}
            {onSetAction && (
              <ActionControl key={`${f.id}-${f.action?.at || ''}`} kind="flag" itemId={f.id} action={f.action}
                statuses={session.action_statuses} busy={busy} onSave={onSetAction} />
            )}
          </Card>
        ))}
      </div>

      {Object.keys(r.reconciliations || {}).length > 0 && (
        <div className="mt-6">
          <h3 className="text-sm font-semibold text-slate-900 mb-2">Bank reconciliation by entity</h3>
          <div className="overflow-x-auto border border-slate-200 rounded-2xl bg-white">
            <table className="min-w-full text-sm">
              <thead className="bg-slate-50 text-left text-slate-500">
                <tr>
                  {['Entity', 'Matched lines', 'Per books', 'Not in books', 'In books, not on statement', 'Per bank', 'Unexplained'].map((h) => (
                    <th key={h} className="px-4 py-2 font-semibold">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums">
                {Object.entries(r.reconciliations).map(([e, x]) => (
                  <tr key={e}>
                    <td className="px-4 py-2 font-medium">{e}</td>
                    <td className="px-4 py-2">{x.matched}</td>
                    <td className="px-4 py-2">{aud(x.book_balance)}</td>
                    <td className="px-4 py-2">{aud(x.not_in_books_total)}</td>
                    <td className="px-4 py-2">{aud(x.outstanding_total)}</td>
                    <td className="px-4 py-2">{x.has_closing_balance ? aud(x.bank_balance) : '—'}</td>
                    <td className="px-4 py-2">{x.has_closing_balance ? aud(x.unexplained_difference) : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      <div className="mt-5"><Button onClick={onNext}>Explain the variances</Button></div>
    </div>
  );
}

function AiToggle({ session, busy, onPreview, onToggle }) {
  const isSample = session.source === 'sample';
  return (
    <Card className="p-4 mb-5 flex flex-wrap items-center justify-between gap-3">
      <div className="max-w-2xl">
        <p className="text-sm font-semibold text-slate-900">Improve wording with AI</p>
        <p className="text-xs text-slate-600 mt-0.5 leading-relaxed">
          {session.ai_enabled
            ? (isSample
              ? 'On. The sample company’s AI wording was prepared in advance from the scrubbed facts; nothing is sent during this session.'
              : 'On. Masked facts for each material variance are sent to the AI provider (tokens, never real names). Every amount and transaction it writes is checked against those facts, and real names are put back only on this computer.')
            : 'Off. Explanations are written by code from the same drivers, and nothing is sent beyond Sidwell’s server.'}
        </p>
      </div>
      <div className="flex items-center gap-2">
        <Button variant="secondary" onClick={onPreview} disabled={busy}>{isSample ? 'What it was written from' : 'What would be sent'}</Button>
        <Button variant={session.ai_enabled ? 'secondary' : 'primary'} onClick={onToggle} disabled={busy}>
          {session.ai_enabled ? 'Turn off' : 'Turn on…'}
        </Button>
      </div>
    </Card>
  );
}

function checkedLine(w) {
  if (w.by !== 'ai') return w.basis || 'Written by code from the drivers below';
  const c = w.checked;
  const base = 'Worded by AI';
  if (!c) return `${base}, every amount and transaction checked against the facts`;
  return `${base} · checked against the ledger: ${c.amounts} ${c.amounts === 1 ? 'amount' : 'amounts'}, ${c.txn_ids} ${c.txn_ids === 1 ? 'transaction' : 'transactions'}`;
}

function VarianceCard({ v, onOpenSource, onSignOff, busy }) {
  const n = useNames();
  const [note, setNote] = useState('');
  const so = v.signoff || { status: 'draft' };
  const drivers = v.drivers;
  const toCheck = v.to_check || [];
  const againstActuals = v.comparison === 'actuals';
  const openDriver = (d) => onOpenSource({
    kind: 'driver', title: d.label, value: d.impact,
    text: d.reason || (d.status === 'Confirmed' ? 'Confirmed: read straight off the data.' : 'Likely: inferred from your company context or the month’s pattern.'),
    txn_ids: d.txn_ids, cited: d.txn_ids,
  });
  const openCheck = (c) => onOpenSource({
    kind: 'driver', title: c.label, value: null, text: c.reason, txn_ids: c.txn_ids, cited: [],
  });
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-xs text-slate-500">{v.entity} · {monthName(v.month)} · {v.section}</p>
          <p className="text-base font-bold text-slate-900">{n(v.account)}</p>
        </div>
        <div>
          {so.status === 'signed_off' && <Badge tone="green">Signed off by {so.by}</Badge>}
          {so.status === 'needs_review' && <Badge tone="amber">Needs review: drivers changed</Badge>}
          {so.status === 'draft' && <Badge>Draft: not final until signed off</Badge>}
        </div>
      </div>
      <div className="grid grid-cols-2 md:grid-cols-5 gap-2 mt-3 text-sm tabular-nums">
        <div><p className="text-[11px] text-slate-500">Actual</p><p className="font-semibold">{aud(v.actual, { cents: false })}</p></div>
        <div><p className="text-[11px] text-slate-500">Budget</p><p>{aud(v.budget, { cents: false })}</p></div>
        <div><p className="text-[11px] text-slate-500">vs budget</p><p className={v.material_budget ? 'font-semibold text-rose-700' : ''}>{audSigned(v.var_budget)}</p></div>
        <div><p className="text-[11px] text-slate-500">Prior month</p><p>{v.prior == null ? '—' : aud(v.prior, { cents: false })}</p></div>
        <div><p className="text-[11px] text-slate-500">vs prior month</p><p className={v.material_prior ? 'font-semibold text-rose-700' : ''}>{audSigned(v.var_prior)}</p></div>
      </div>
      {v.comparison && (
        <p className="mt-2 text-[11px] text-slate-500">
          {againstActuals
            ? 'Compared with actuals (the prior month): Confirmed drivers only, read straight off the ledger.'
            : 'Compared with budget: assumptions come in, so inferred drivers are shown and tagged Likely.'}
        </p>
      )}

      <blockquote className="mt-4 text-sm text-slate-800 leading-relaxed border border-slate-200 rounded-xl p-3.5 bg-slate-50">
        {n(v.wording.text)}
        <footer className="text-[11px] text-slate-500 mt-2">
          {checkedLine(v.wording)}
          {v.wording.note ? ` · ${v.wording.note}` : ''}
        </footer>
      </blockquote>

      <table className="w-full text-sm mt-4">
        <thead className="text-left text-[11px] uppercase tracking-wider text-slate-500">
          <tr><th className="py-1.5 font-semibold">Driver</th><th className="py-1.5 font-semibold text-right">$ impact</th><th /></tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {drivers.map((d, i) => (
            <tr key={i} className="align-top">
              <td className="py-2 pr-3">
                <div className="flex items-start gap-2"><StatusBadge status={d.status} /><span className="text-slate-800">{n(d.label)}</span></div>
                {d.reason && <p className="text-[11px] text-slate-500 mt-0.5 ml-1 leading-snug">{n(d.reason)}</p>}
              </td>
              <td className="py-2 text-right tabular-nums whitespace-nowrap">{audSigned(d.impact)}</td>
              <td className="py-2 pl-3 text-right whitespace-nowrap">
                <Button variant="link" onClick={() => openDriver(d)}>{d.txn_ids.length} txns</Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {toCheck.length > 0 && (
        <div className="mt-4 rounded-xl border border-blue-200 bg-blue-50/40 p-3.5">
          <p className="text-sm font-semibold text-slate-900">Needs checking</p>
          <p className="text-[11px] text-slate-600 mt-0.5">Not drivers. These match your notes, but the ledger doesn’t confirm them, so they aren’t counted in a comparison with actuals.</p>
          <ul className="mt-2 space-y-2 text-sm">
            {toCheck.map((c, i) => (
              <li key={i} className="flex items-start justify-between gap-3">
                <div>
                  <div className="flex items-start gap-2"><StatusBadge status={c.status} /><span className="text-slate-800">{n(c.label)}</span></div>
                  <p className="text-[11px] text-slate-500 mt-0.5 ml-1 leading-snug">{n(c.reason)}</p>
                </div>
                <Button variant="link" className="shrink-0" onClick={() => openCheck(c)}>{c.txn_ids.length} txns</Button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {so.status !== 'signed_off' && (
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Optional note for the sign-off"
            className="flex-1 min-w-[200px] border border-slate-300 rounded-lg px-3 py-2 text-sm" />
          <Button onClick={() => onSignOff(v.key, note)} disabled={busy}>Sign off</Button>
        </div>
      )}
      {so.status === 'signed_off' && so.note && <p className="text-xs text-slate-500 mt-3">Note: {so.note}</p>}
    </Card>
  );
}

export function ExplainStep({ session, busy, onOpenSource, onSignOff, onAiPreview, onAiToggle, onNext }) {
  const vs = session.results.variances;
  const signed = vs.filter((v) => v.signoff?.status === 'signed_off').length;
  return (
    <div>
      <StepHeader number={6} title="Why the numbers moved">
        Every material variance against budget or the prior month, with its top drivers and their $ impact.
        “Confirmed” comes straight from the data. Against budget, inferred drivers are shown and tagged “Likely”; against
        actuals only, drivers are Confirmed and anything inferred is listed separately to check. Nothing counts as final
        until a person signs it off.
      </StepHeader>
      <AiToggle session={session} busy={busy} onPreview={onAiPreview} onToggle={onAiToggle} />
      <p className="text-sm text-slate-600 mb-3">{signed} of {vs.length} signed off</p>
      <div className="space-y-4">
        {vs.length === 0 && <Card className="p-5 text-sm text-slate-600">No variance is material at the current materiality setting.</Card>}
        {vs.map((v) => <VarianceCard key={v.key} v={v} busy={busy} onOpenSource={onOpenSource} onSignOff={onSignOff} />)}
      </div>
      <div className="mt-5"><Button onClick={onNext}>See the audit log</Button></div>
    </div>
  );
}
