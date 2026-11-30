import React, { useCallback, useEffect, useState } from 'react';
import { API_ENDPOINTS, apiDownload, apiFetch } from '../../config/api';
import { lastFullMonth, monthLabel } from '../close/format';

const C = API_ENDPOINTS;

// Creating the demo group writes a fictional Australian parent with Indian,
// UAE and New Zealand subsidiaries into the signed-in org. That is useful for
// a demo and wrong in a customer's workspace, where it would sit alongside
// their real entities, so it is off unless a build asks for it.
const DEMO_DATA_ENABLED = process.env.REACT_APP_DEMO_DATA === 'true';

function money(n, cur = '') {
  if (n == null || Number.isNaN(Number(n))) return '—';
  const v = Number(n);
  const s = Math.abs(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return `${v < 0 ? '−' : ''}${s}${cur ? ` ${cur}` : ''}`;
}

function Badge({ tone = 'bg-slate-100 text-slate-700', children }) {
  return <span className={`text-[11px] font-semibold px-2 py-0.5 rounded-full whitespace-nowrap ${tone}`}>{children}</span>;
}

const STATUS_TONE = {
  approved: 'bg-emerald-50 text-emerald-800', matched: 'bg-emerald-50 text-emerald-800',
  suggested: 'bg-blue-50 text-blue-800', proposed: 'bg-blue-50 text-blue-800', draft: 'bg-blue-50 text-blue-800',
  rejected: 'bg-slate-100 text-slate-600', superseded: 'bg-slate-100 text-slate-600',
  break: 'bg-rose-50 text-rose-800', blocked: 'bg-rose-50 text-rose-800',
};
const CAUSE = { in_transit: 'In transit', fx: 'Exchange rate', not_booked: 'Not booked', mismatch: 'Unexplained' };
const KIND = { intercompany: 'Intercompany', investment: 'Investment', nci: 'Non-controlling interest' };

function Card({ title, right, children }) {
  return (
    <section className="bg-white border border-slate-200 rounded-2xl p-5">
      {(title || right) && (
        <div className="flex items-center justify-between gap-3 mb-3">
          <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
          {right}
        </div>
      )}
      {children}
    </section>
  );
}

function Btn({ onClick, children, primary, disabled, small }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled}
      className={`${small ? 'text-xs px-2.5 py-1' : 'text-sm px-4 py-2'} font-semibold rounded-xl disabled:opacity-50 ${
        primary ? 'bg-slate-900 text-white hover:bg-slate-800' : 'border border-slate-300 text-slate-800 hover:bg-slate-50'}`}>
      {children}
    </button>
  );
}

// --- setup: entities and mapping review -------------------------------------------------

function MappingReview({ entity, group, act, onChanged }) {
  const [data, setData] = useState(null);
  const load = useCallback(() => act(async () => setData(await apiFetch(C.consolidationMappings(entity.id)))), [act, entity.id]);
  useEffect(() => { load(); }, [load]);
  const patch = (m, body) => act(async () => { await apiFetch(C.consolidationMapping(m.id), { method: 'PATCH', body }); await load(); onChanged(); });
  const suggest = () => act(async () => { await apiFetch(C.consolidationSuggest(entity.id), { method: 'POST' }); await load(); onChanged(); });
  const approveConfident = () => act(async () => {
    await apiFetch(C.consolidationApproveMappings(entity.id), { method: 'POST', body: { min_confidence: 0.9 } });
    await load(); onChanged();
  });
  const others = group.entities.filter((e) => e.id !== entity.id);
  const accountById = Object.fromEntries(group.accounts.map((a) => [a.id, a]));
  if (!data) return <p className="text-sm text-slate-500">Loading mappings…</p>;
  return (
    <div>
      <div className="flex flex-wrap gap-2 mb-3">
        <Btn small onClick={suggest}>Suggest mappings</Btn>
        <Btn small onClick={approveConfident}>Approve suggestions ≥ 90% confident</Btn>
        <span className="text-xs text-slate-500 self-center">
          {data.coverage.approved} of {data.coverage.accounts} approved
        </span>
      </div>
      {data.mappings.length === 0 ? (
        <p className="text-sm text-slate-500">No mappings yet. Suggest mappings to read this entity's chart of accounts.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-left text-xs text-slate-500 border-b">
              <th className="py-2 pr-3">Entity account</th><th className="pr-3">Group account</th>
              <th className="pr-3">Counterparty</th><th className="pr-3">Why</th><th className="pr-3">Status</th><th />
            </tr></thead>
            <tbody>
              {data.mappings.map((m) => {
                const ga = accountById[m.group_account_id];
                return (
                  <tr key={m.id} className="border-b border-slate-100 align-top">
                    <td className="py-2 pr-3"><div className="font-medium text-slate-900">{m.source_account_id} {m.source_account_name}</div>
                      <div className="text-xs text-slate-500">{m.source_account_type || 'No type'}</div></td>
                    <td className="pr-3 py-2">
                      <select className="border border-slate-300 rounded-lg px-2 py-1 text-sm max-w-[220px]" value={m.group_account_id || ''}
                        onChange={(e) => patch(m, { group_account_id: e.target.value ? Number(e.target.value) : null })}>
                        <option value="">Not mapped</option>
                        {group.accounts.map((a) => <option key={a.id} value={a.id}>{a.code} {a.name}</option>)}
                      </select>
                    </td>
                    <td className="pr-3 py-2">
                      {ga?.is_intercompany ? (
                        <select className="border border-slate-300 rounded-lg px-2 py-1 text-sm" value={m.counterparty_entity_id || ''}
                          onChange={(e) => patch(m, { counterparty_entity_id: e.target.value ? Number(e.target.value) : null })}>
                          <option value="">Choose…</option>
                          {others.map((o) => <option key={o.id} value={o.id}>{o.code}</option>)}
                        </select>
                      ) : <span className="text-xs text-slate-400">—</span>}
                    </td>
                    <td className="pr-3 py-2 text-xs text-slate-600 max-w-[260px]">
                      {m.reason}{m.confidence != null && <span className="text-slate-400"> · {Math.round(m.confidence * 100)}%</span>}
                      {m.suggested_by === 'ai' && <Badge tone="bg-violet-50 text-violet-800">AI</Badge>}
                    </td>
                    <td className="pr-3 py-2"><Badge tone={STATUS_TONE[m.status]}>{m.status}</Badge></td>
                    <td className="py-2 whitespace-nowrap">
                      {m.status !== 'approved' && <Btn small onClick={() => patch(m, { status: 'approved' })} disabled={!m.group_account_id}>Approve</Btn>}
                      {m.status !== 'rejected' && <span className="ml-1"><Btn small onClick={() => patch(m, { status: 'rejected' })}>Reject</Btn></span>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function NumberField({ value, onSave, label }) {
  const [v, setV] = useState(value ?? '');
  useEffect(() => { setV(value ?? ''); }, [value]);
  const commit = () => {
    const next = v === '' ? null : Number(v);
    if (next !== (value ?? null) && (next === null || !Number.isNaN(next))) onSave(next);
  };
  return (
    <input type="number" step="any" aria-label={label} value={v} onChange={(e) => setV(e.target.value)} onBlur={commit}
      onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); }}
      className="border border-slate-300 rounded-lg px-2 py-1 w-28 text-sm" />
  );
}

function AccessPanel({ group, act }) {
  const [users, setUsers] = useState(null);
  const [denied, setDenied] = useState(false);
  const load = useCallback(() => act(async () => {
    try { setUsers(await apiFetch(C.consolidationAccess)); } catch (e) {
      if (/owner/i.test(e.message)) setDenied(true); else throw e;
    }
  }), [act]);
  useEffect(() => { load(); }, [load]);
  if (denied || !users) return null;
  const codes = group.entities.map((e) => e.code);
  const toggle = (u, code) => act(async () => {
    const has = u.entity_codes.includes(code);
    const next = has ? u.entity_codes.filter((c) => c !== code) : [...u.entity_codes, code];
    await apiFetch(C.consolidationAccessUser(u.user_id), { method: 'PUT', body: { entity_codes: next } });
    await load();
  });
  return (
    <Card title="Who sees which entities">
      <p className="text-xs text-slate-500 mb-3">
        No entities ticked means the whole group (CFO, group controller). Ticking entities limits a person to them.
        Access that comes from your company's directory groups (SSO) is marked and changes there.
      </p>
      <table className="w-full text-sm">
        <thead><tr className="text-left text-xs text-slate-500 border-b">
          <th className="py-2 pr-3">Person</th>{codes.map((c) => <th key={c} className="pr-3">{c}</th>)}<th>Scope</th>
        </tr></thead>
        <tbody>
          {users.map((u) => (
            <tr key={u.user_id} className="border-b border-slate-100">
              <td className="py-2 pr-3">{u.name || u.email || `User ${u.user_id}`}
                {u.role === 'owner' && <span className="ml-1"><Badge>owner</Badge></span>}</td>
              {codes.map((c) => (
                <td key={c} className="pr-3">
                  <input type="checkbox" aria-label={`${u.email || u.user_id} ${c}`} checked={u.entity_codes.includes(c)}
                    disabled={u.role === 'owner'} onChange={() => toggle(u, c)} />
                </td>
              ))}
              <td className="text-xs text-slate-600">
                {u.scope === 'group' ? 'Whole group' : u.entity_codes.join(', ')}
                {u.sources.includes('sso') && <span className="ml-1"><Badge tone="bg-violet-50 text-violet-800">SSO</Badge></span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

function SetupTab({ group, act, reload }) {
  const [open, setOpen] = useState(null);
  const saveEntity = (e, body) => act(async () => {
    await apiFetch(C.consolidationEntity(e.id), { method: 'PATCH', body });
    await reload();
  });
  const byId = Object.fromEntries(group.entities.map((e) => [e.id, e]));
  return (
    <div className="space-y-4">
      <Card title="Entities">
        <table className="w-full text-sm">
          <thead><tr className="text-left text-xs text-slate-500 border-b">
            <th className="py-2 pr-3">Entity</th><th className="pr-3">Currency</th><th className="pr-3">Parent</th>
            <th className="pr-3">Owned %</th><th className="pr-3">Investment cost ({group.presentation_currency})</th>
            <th className="pr-3">Mapping</th><th />
          </tr></thead>
          <tbody>
            {group.entities.map((e) => (
              <React.Fragment key={e.id}>
                <tr className="border-b border-slate-100">
                  <td className="py-2 pr-3"><span className="font-semibold">{e.code}</span> {e.name}
                    {!e.data_source_id && <span className="ml-2"><Badge tone="bg-amber-50 text-amber-800">No ledger</Badge></span>}</td>
                  <td className="pr-3">{e.functional_currency}</td>
                  <td className="pr-3">{e.parent_entity_id ? byId[e.parent_entity_id]?.code : 'Top parent'}</td>
                  <td className="pr-3">
                    {e.parent_entity_id ? (
                      <NumberField label={`${e.code} ownership`} value={e.ownership_pct}
                        onSave={(v) => saveEntity(e, { ownership_pct: v })} />
                    ) : '100'}
                  </td>
                  <td className="pr-3">
                    {e.parent_entity_id ? (
                      <NumberField label={`${e.code} investment cost`} value={e.investment_cost}
                        onSave={(v) => saveEntity(e, { investment_cost: v })} />
                    ) : <span className="text-xs text-slate-400">—</span>}
                  </td>
                  <td className="pr-3">
                    <Badge tone={e.mapping.complete ? STATUS_TONE.approved : STATUS_TONE.suggested}>
                      {e.mapping.complete ? 'Complete' : `${e.mapping.unmapped} to review`}
                    </Badge>
                  </td>
                  <td className="text-right">
                    <Btn small onClick={() => setOpen(open === e.id ? null : e.id)}>{open === e.id ? 'Close' : 'Review mappings'}</Btn>
                  </td>
                </tr>
                {open === e.id && (
                  <tr><td colSpan={7} className="py-3 bg-slate-50 px-3 rounded-lg">
                    <MappingReview entity={e} group={group} act={act} onChanged={reload} />
                  </td></tr>
                )}
              </React.Fragment>
            ))}
          </tbody>
        </table>
      </Card>
      <Card title={`Group chart of accounts (${group.accounts.length})`}>
        <div className="grid sm:grid-cols-2 gap-x-6 text-sm">
          {group.accounts.map((a) => (
            <div key={a.id} className="flex justify-between py-1 border-b border-slate-100">
              <span>{a.code} {a.name} {a.is_intercompany && <Badge tone="bg-violet-50 text-violet-800">IC</Badge>}
                {a.role && <span className="ml-1"><Badge>{a.role === 'investment' ? 'investment' : 'share capital'}</Badge></span>}</span>
              <span className="text-xs text-slate-500">{a.fx_method}</span>
            </div>
          ))}
        </div>
      </Card>
      <AccessPanel group={group} act={act} />
    </div>
  );
}

// --- rates -----------------------------------------------------------------------------------

function RatesTab({ group, month, act }) {
  const [data, setData] = useState(null);
  const [draft, setDraft] = useState({});
  const load = useCallback(() => act(async () => {
    const d = await apiFetch(C.consolidationRates(group.id, month));
    setData(d);
    const byCur = Object.fromEntries(d.rates.map((r) => [r.currency, r]));
    setDraft(Object.fromEntries(d.needed.map((c) => [c, {
      closing_rate: byCur[c]?.closing_rate ?? '', average_rate: byCur[c]?.average_rate ?? '',
      historical_rate: byCur[c]?.historical_rate ?? '', source: byCur[c]?.source ?? '',
    }])));
  }), [act, group.id, month]);
  useEffect(() => { load(); }, [load]);
  const set = (cur, k, v) => setDraft((d) => ({ ...d, [cur]: { ...d[cur], [k]: v } }));
  const save = () => act(async () => {
    const rates = Object.entries(draft).filter(([, r]) => r.closing_rate && r.average_rate).map(([currency, r]) => ({
      currency, closing_rate: Number(r.closing_rate), average_rate: Number(r.average_rate),
      historical_rate: r.historical_rate ? Number(r.historical_rate) : null, source: r.source || null,
    }));
    if (rates.length) await apiFetch(C.consolidationRates(group.id, month), { method: 'PUT', body: { rates } });
    await load();
  });
  if (!data) return null;
  return (
    <Card title={`Exchange rates for ${monthLabel(month)}`} right={<Btn primary onClick={save}>Save rates</Btn>}>
      <p className="text-xs text-slate-500 mb-3">{data.presentation_currency} per 1 unit. Closing for the balance sheet, average for P&amp;L, historical for equity.</p>
      <table className="w-full text-sm">
        <thead><tr className="text-left text-xs text-slate-500 border-b">
          <th className="py-2">Currency</th><th>Closing</th><th>Average</th><th>Historical</th><th>Source</th>
        </tr></thead>
        <tbody>
          {data.needed.map((c) => (
            <tr key={c} className="border-b border-slate-100">
              <td className="py-2 font-semibold">{c} {data.missing.includes(c) && <Badge tone={STATUS_TONE.break}>Missing</Badge>}</td>
              {['closing_rate', 'average_rate', 'historical_rate', 'source'].map((k) => (
                <td key={k} className="pr-2 py-1">
                  <input className="border border-slate-300 rounded-lg px-2 py-1 w-full max-w-[140px]" value={draft[c]?.[k] ?? ''}
                    type={k === 'source' ? 'text' : 'number'} step="any" onChange={(e) => set(c, k, e.target.value)} aria-label={`${c} ${k}`} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

// --- consolidate -------------------------------------------------------------------------------

function ConsolidateTab({ group, month, act }) {
  const [run, setRun] = useState(null);
  const [drill, setDrill] = useState(null);
  const [chain, setChain] = useState(null);
  const cur = group.presentation_currency;

  const load = useCallback(() => act(async () => {
    const runs = await apiFetch(C.consolidationRuns(group.id, month));
    const latest = runs.find((r) => r.status !== 'superseded');
    setRun(latest ? await apiFetch(C.consolidationRun(latest.id)) : null);
    setChain(await apiFetch(C.consolidationAuditVerify));
  }), [act, group.id, month]);
  useEffect(() => { load(); }, [load]);

  const consolidate = () => act(async () => {
    setDrill(null);
    setRun(await apiFetch(C.consolidationRuns(group.id), { method: 'POST', body: { month } }));
    setChain(await apiFetch(C.consolidationAuditVerify));
  });
  const decide = (e, status) => act(async () => setRun(await apiFetch(C.consolidationElimination(e.id), { method: 'PATCH', body: { status } })));
  const approve = () => act(async () => { setRun(await apiFetch(C.consolidationApprove(run.id), { method: 'POST' })); setChain(await apiFetch(C.consolidationAuditVerify)); });
  const reopen = () => act(async () => setRun(await apiFetch(C.consolidationReopen(run.id), { method: 'POST' })));
  const openDrill = (code) => act(async () => setDrill(await apiFetch(C.consolidationDrill(run.id, code))));
  const download = () => act(() => apiDownload(C.consolidationEvidence(run.id), undefined, `consolidation-${month}-evidence.xlsx`));

  const entityCodes = run ? run.translations.map((t) => t.code) : [];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Btn primary onClick={consolidate} disabled={run?.status === 'approved'}>{run ? 'Consolidate again' : 'Consolidate'}</Btn>
        {run && <Btn onClick={download}>Download evidence pack</Btn>}
        {run?.status === 'draft' && <Btn onClick={approve} disabled={run.blockers.length > 0}>Approve consolidation</Btn>}
        {run?.status === 'approved' && <Btn onClick={reopen}>Reopen</Btn>}
        {run && <Badge tone={STATUS_TONE[run.status]}>{run.status}</Badge>}
        {chain && (
          <Badge tone={chain.ok ? STATUS_TONE.approved : STATUS_TONE.break}>
            {chain.ok ? `Audit chain verified · ${chain.entries} entries` : `Audit chain broken at ${chain.broken_at}`}
          </Badge>
        )}
      </div>

      {run?.scoped_to && (
        <div className="bg-blue-50 border border-blue-200 text-blue-900 text-sm rounded-xl px-4 py-3">
          You can see {run.scoped_to.join(', ')} only: their translated figures, intercompany pairs and entries.
          Group totals, approval and the evidence pack are for group-wide users.
        </div>
      )}
      {!run ? (
        <Card><p className="text-sm text-slate-600">Not consolidated yet for {monthLabel(month)}.</p></Card>
      ) : (
        <>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            {[
              ['Entities', run.summary.entities],
              ['Intercompany pairs', run.summary.ic_pairs],
              ['Breaks', `${run.summary.ic_breaks} · ${money(run.summary.ic_break_total, cur)}`],
              ['Translation reserve', money(run.summary.cta_total, cur)],
            ].map(([k, v]) => (
              <div key={k} className="bg-white border border-slate-200 rounded-2xl p-4">
                <div className="text-xs text-slate-500">{k}</div><div className="text-lg font-semibold text-slate-900">{v}</div>
              </div>
            ))}
          </div>

          {(run.blockers.length > 0 || run.warnings.length > 0) && (
            <Card>
              {run.blockers.map((b) => <p key={b} className="text-sm text-rose-800">• {b}</p>)}
              {run.warnings.map((w) => <p key={w} className="text-sm text-amber-800">• {w}</p>)}
            </Card>
          )}

          <Card title="Intercompany matching">
            <table className="w-full text-sm">
              <thead><tr className="text-left text-xs text-slate-500 border-b">
                <th className="py-2 pr-3">Pair</th><th className="pr-3 text-right">Side A</th><th className="pr-3 text-right">Side B</th>
                <th className="pr-3 text-right">Difference</th><th className="pr-3">Status</th><th>Why</th>
              </tr></thead>
              <tbody>
                {run.intercompany.map((m) => (
                  <tr key={m.pair} className="border-b border-slate-100 align-top">
                    <td className="py-2 pr-3 font-medium">{m.pair}</td>
                    <td className="pr-3 text-right tabular-nums">{money(m.a_translated)}</td>
                    <td className="pr-3 text-right tabular-nums">{money(m.b_translated)}</td>
                    <td className="pr-3 text-right tabular-nums">{money(m.difference)}</td>
                    <td className="pr-3"><Badge tone={STATUS_TONE[m.status]}>{m.status === 'break' ? CAUSE[m.cause] : 'Matched'}</Badge></td>
                    <td className="py-2 text-xs text-slate-700 max-w-[380px]">{m.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>

          <Card title="Elimination entries">
            <div className="space-y-3">
              {run.eliminations.map((e) => (
                <div key={e.id} className="border border-slate-200 rounded-xl p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                    <div className="text-sm font-medium text-slate-900">
                      <span className="mr-2"><Badge>{KIND[e.kind] || e.kind}</Badge></span>{e.description}
                    </div>
                    <div className="flex items-center gap-1">
                      <Badge tone={STATUS_TONE[e.status]}>{e.status}</Badge>
                      {run.status !== 'approved' && e.status !== 'approved' && <Btn small onClick={() => decide(e, 'approved')}>Approve</Btn>}
                      {run.status !== 'approved' && e.status !== 'rejected' && <Btn small onClick={() => decide(e, 'rejected')}>Reject</Btn>}
                    </div>
                  </div>
                  <table className="w-full text-xs">
                    <tbody>
                      {e.lines.map((l, i) => (
                        <tr key={i} className="border-t border-slate-100">
                          <td className="py-1 pr-2">{l.code} {l.name}</td><td className="pr-2 text-slate-500">{l.entity_code || ''}</td>
                          <td className="pr-2 text-right tabular-nums">{l.debit ? money(l.debit) : ''}</td>
                          <td className="text-right tabular-nums">{l.credit ? money(l.credit) : ''}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ))}
            </div>
          </Card>

          <Card title={`Consolidated trial balance (${cur})`}
            right={<span className="text-xs text-slate-500">Out of balance: {money(run.consolidated_tb.out_of_balance)}</span>}>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="text-left text-xs text-slate-500 border-b">
                  <th className="py-2 pr-3">Account</th>
                  {entityCodes.map((c) => <th key={c} className="pr-3 text-right">{c}</th>)}
                  <th className="pr-3 text-right">Eliminations</th><th className="pr-3 text-right">Consolidated</th>
                  <th className="text-right">Incl. proposed</th>
                </tr></thead>
                <tbody>
                  {run.consolidated_tb.rows.map((r) => (
                    <tr key={r.code} className="border-b border-slate-100">
                      <td className="py-1.5 pr-3">
                        {r.group_account_id ? (
                          <button type="button" className="text-left hover:underline" onClick={() => openDrill(r.code)}>{r.code} {r.name}</button>
                        ) : <span>{r.code} {r.name}</span>}
                      </td>
                      {entityCodes.map((c) => <td key={c} className="pr-3 text-right tabular-nums">{r.by_entity[c] != null ? money(r.by_entity[c]) : ''}</td>)}
                      <td className="pr-3 text-right tabular-nums">{r.eliminations_approved ? money(r.eliminations_approved) : ''}</td>
                      <td className="pr-3 text-right tabular-nums font-semibold">{money(r.consolidated)}</td>
                      <td className="text-right tabular-nums text-slate-500">{money(r.pro_forma)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          {drill && (
            <Card title={`GL lines behind ${drill.code}`} right={<Btn small onClick={() => setDrill(null)}>Close</Btn>}>
              {drill.lines.length === 0 ? <p className="text-sm text-slate-500">No GL detail on file for this account this month.</p> : (
                <table className="w-full text-xs">
                  <thead><tr className="text-left text-slate-500 border-b">
                    <th className="py-1 pr-2">Date</th><th className="pr-2">Entity</th><th className="pr-2">Doc</th><th className="pr-2">Counterparty</th>
                    <th className="pr-2">Memo</th><th className="pr-2 text-right">Local</th><th className="text-right">{cur} (avg)</th>
                  </tr></thead>
                  <tbody>
                    {drill.lines.map((l, i) => (
                      <tr key={i} className="border-b border-slate-100">
                        <td className="py-1 pr-2">{l.txn_date}</td><td className="pr-2">{l.entity}</td><td className="pr-2">{l.doc_number}</td>
                        <td className="pr-2">{l.counterparty}</td><td className="pr-2">{l.memo}</td>
                        <td className="pr-2 text-right tabular-nums">{money(l.local, l.currency)}</td>
                        <td className="text-right tabular-nums">{money(l.translated)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Card>
          )}
        </>
      )}
    </div>
  );
}

// --- page -----------------------------------------------------------------------------------------

export default function ConsolidationWorkspace() {
  const [groups, setGroups] = useState(null);
  const [groupId, setGroupId] = useState(null);
  const [group, setGroup] = useState(null);
  const [tab, setTab] = useState('consolidate');
  // lastFullMonth(), not a hardcoded '2026-10': a pinned month silently
  // shows the wrong period to anyone opening this after October 2026.
  // CloseWorkspace.js:542 already does it this way.
  const [month, setMonth] = useState(lastFullMonth());
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  // Every action shows its error on the page; nothing is rethrown to React.
  const act = useCallback(async (fn) => {
    setError(null);
    setBusy(true);
    try { await fn(); } catch (e) { setError(e.message || String(e)); } finally { setBusy(false); }
  }, []);

  const loadGroups = useCallback(() => act(async () => {
    const gs = await apiFetch(C.consolidationGroups);
    setGroups(gs);
    setGroupId((id) => id || gs[0]?.id || null);
  }), [act]);
  const loadGroup = useCallback(() => groupId && act(async () => setGroup(await apiFetch(C.consolidationGroup(groupId)))), [act, groupId]);
  useEffect(() => { loadGroups(); }, [loadGroups]);
  useEffect(() => { loadGroup(); }, [loadGroup]);

  const createDemo = () => act(async () => {
    const g = await apiFetch(C.consolidationDemo, { method: 'POST' });
    setGroupId(g.id);
    setMonth(g.month);
    await loadGroups();
  });

  return (
    <div className="h-full overflow-y-auto bg-slate-50">
      <div className="max-w-6xl mx-auto px-4 sm:px-6 py-6 space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold text-slate-900">Group consolidation</h1>
            <p className="text-sm text-slate-500">Translate each entity, match intercompany, eliminate and approve.</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {groups?.length > 0 && (
              <select className="border border-slate-300 rounded-xl px-3 py-2 text-sm bg-white" value={groupId || ''}
                onChange={(e) => setGroupId(Number(e.target.value))} aria-label="Group">
                {groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
              </select>
            )}
            <input type="month" className="border border-slate-300 rounded-xl px-3 py-2 text-sm bg-white" value={month}
              onChange={(e) => setMonth(e.target.value)} aria-label="Month" />
            {DEMO_DATA_ENABLED && <Btn onClick={createDemo}>Create demo group</Btn>}
          </div>
        </div>

        {error && <div className="bg-rose-50 border border-rose-200 text-rose-800 text-sm rounded-xl px-4 py-3">{error}</div>}
        {busy && <div className="text-xs text-slate-500">Working…</div>}

        {groups && groups.length === 0 && (
          <Card title="No groups yet">
            {DEMO_DATA_ENABLED ? (
              <>
                <p className="text-sm text-slate-600 mb-3">
                  Create the demo group: an Australian parent with Indian, UAE and New Zealand subsidiaries, with two intercompany breaks to explain.
                </p>
                <Btn primary onClick={createDemo}>Create demo group</Btn>
              </>
            ) : (
              <p className="text-sm text-slate-600">
                A group needs its entities and an account mapping before it can be
                consolidated. Set those up under Entities &amp; mapping once a group exists.
              </p>
            )}
          </Card>
        )}

        {group && (
          <>
            <div className="flex gap-1 border-b border-slate-200">
              {[['consolidate', 'Consolidate'], ['rates', 'Exchange rates'], ['setup', 'Entities & mapping']].map(([k, label]) => (
                <button key={k} type="button" onClick={() => setTab(k)}
                  className={`px-3 py-2 text-sm font-medium -mb-px border-b-2 ${tab === k ? 'border-slate-900 text-slate-900' : 'border-transparent text-slate-500 hover:text-slate-800'}`}>
                  {label}
                </button>
              ))}
            </div>
            {tab === 'setup' && <SetupTab group={group} act={act} reload={loadGroup} />}
            {tab === 'rates' && <RatesTab key={`${group.id}-${month}`} group={group} month={month} act={act} />}
            {tab === 'consolidate' && <ConsolidateTab key={`${group.id}-${month}`} group={group} month={month} act={act} />}
          </>
        )}
      </div>
    </div>
  );
}
