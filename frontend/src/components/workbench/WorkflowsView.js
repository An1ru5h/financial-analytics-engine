import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { API_ENDPOINTS, apiFetch, apiUpload, apiDownload } from '../../config/api';
import ResultPanel, { fmt } from './ResultPanel';

const QUALITY = {
  ok: { label: 'No issues', cls: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
  warn: { label: 'Check notes', cls: 'bg-amber-50 text-amber-800 border-amber-200' },
  fail: { label: "Doesn't tie", cls: 'bg-rose-50 text-rose-700 border-rose-200' },
};

const btn = 'inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg text-sm font-semibold transition disabled:opacity-50 disabled:cursor-not-allowed';
const primaryBtn = `${btn} bg-blue-600 text-white hover:bg-blue-700`;
const secondaryBtn = `${btn} bg-white text-slate-800 border border-slate-300 hover:bg-slate-50`;
const input = 'px-2.5 py-1.5 rounded-lg border border-slate-300 text-sm bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500';

/** Short, readable alias from a file name. It appears in output column names
 * when two sources share a column (e.g. description_budget), so keep it legible. */
function makeAlias(label, taken) {
  const base = (label || 'source').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 24) || 'source';
  let alias = base;
  let n = 2;
  while (taken.includes(alias)) alias = `${base}_${n++}`;
  return alias;
}

/** Columns after joins, using the same clash rule as the backend. */
function joinedColumns(sources, joins) {
  if (!sources.length) return [];
  const cols = [...sources[0].columns];
  joins.forEach((j) => {
    const other = sources.find((s) => s.alias === j.right);
    if (!other) return;
    other.columns.forEach((c) => {
      if (j.right_on.includes(c)) return;
      cols.push(cols.includes(c) ? `${c}_${j.right}` : c);
    });
  });
  return cols;
}

function FileCard({ src, isPrimary, onMakePrimary, onRemove }) {
  const [open, setOpen] = useState(false);
  const p = src.profile;
  const q = QUALITY[p.quality_status] || QUALITY.ok;
  const issues = p.quality.filter((f) => f.status !== 'ok');
  return (
    <div className={`rounded-xl border p-3 ${isPrimary ? 'border-blue-400 ring-1 ring-blue-200' : 'border-slate-200'}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="font-semibold text-slate-900 truncate" title={src.label}>{src.label}</p>
          <p className="text-xs text-slate-600">
            {p.identity.kind} · {p.rows.toLocaleString()} rows · {p.columns.length} columns
            {p.identity.confidence === 'low' && ' · best guess'}
          </p>
        </div>
        <span className={`shrink-0 px-2 py-0.5 rounded-full border text-[11px] font-semibold ${q.cls}`}>{q.label}</span>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
        {isPrimary ? (
          <span className="px-2 py-0.5 rounded-full bg-blue-50 text-blue-700 font-semibold">Primary source</span>
        ) : (
          <button type="button" className="text-blue-700 font-semibold hover:underline" onClick={onMakePrimary}>Make primary</button>
        )}
        {issues.length > 0 && (
          <button type="button" className="text-slate-700 font-semibold hover:underline" onClick={() => setOpen(!open)} aria-expanded={open}>
            {open ? 'Hide' : 'Show'} {issues.length} data-quality note{issues.length > 1 ? 's' : ''}
          </button>
        )}
        <button type="button" className="ml-auto text-slate-500 hover:text-rose-700" onClick={onRemove}>Remove</button>
      </div>
      {open && (
        <ul className="mt-2 space-y-1.5 text-xs">
          {issues.map((f, i) => (
            <li key={i} className={f.status === 'fail' ? 'text-rose-700' : 'text-amber-900'}>
              <span className="font-semibold">{f.check}:</span> {f.detail}
              {f.rows && f.rows.length > 0 && <span className="text-slate-500"> Rows {f.rows.join(', ')}{f.rows.length >= 10 ? '…' : ''}.</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ChangesList({ changes }) {
  return (
    <ul className="space-y-1 text-sm">
      {changes.map((c, i) => (
        <li key={i} className={c.severity === 'blocking' ? 'text-rose-700' : 'text-amber-900'}>
          <span className="font-semibold">{c.severity === 'blocking' ? 'Blocking' : 'Confirm'}:</span> {c.detail}
        </li>
      ))}
    </ul>
  );
}

// ------------------------------------------------------------------ builder

function Builder({ datasets, onDataChanged, onSaved }) {
  const [sources, setSources] = useState([]); // {alias, dataset_id, label, columns, profile}
  const [joins, setJoins] = useState({}); // alias -> {left_on, right_on, how, include, suggestions}
  const [filters, setFilters] = useState([]);
  const [groupBy, setGroupBy] = useState([]);
  const [sums, setSums] = useState([]);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [saveName, setSaveName] = useState('');
  const [savedMsg, setSavedMsg] = useState('');

  const addSource = useCallback((entry) => {
    setSources((cur) => (cur.some((s) => s.dataset_id === entry.dataset_id) ? cur
      : [...cur, { ...entry, alias: makeAlias(entry.label, cur.map((s) => s.alias)) }]));
    setResult(null);
  }, []);

  const onFiles = async (fileList) => {
    if (!fileList || !fileList.length) return;
    setBusy('upload'); setError('');
    const fd = new FormData();
    Array.from(fileList).forEach((f) => fd.append('files', f));
    try {
      const res = await apiUpload(API_ENDPOINTS.workbenchUpload, fd);
      const errs = [];
      res.files.forEach((f) => {
        if (f.error) { errs.push(`${f.filename}: ${f.error}`); return; }
        addSource({ dataset_id: f.dataset_id, label: f.name,
          columns: f.profile.columns.map((c) => c.name), profile: f.profile });
      });
      if (errs.length) setError(errs.join(' '));
      onDataChanged && onDataChanged();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy('');
    }
  };

  const addExisting = async (id) => {
    if (!id) return;
    setBusy('upload'); setError('');
    try {
      const res = await apiFetch(API_ENDPOINTS.workbenchProfile(id));
      addSource({ dataset_id: Number(id), label: res.name,
        columns: res.profile.columns.map((c) => c.name), profile: res.profile });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy('');
    }
  };

  // Suggest join keys for each non-primary source against the primary.
  useEffect(() => {
    if (sources.length < 2) return;
    const primary = sources[0];
    sources.slice(1).forEach((s) => {
      const existing = joins[s.alias];
      if (existing && existing.primary === primary.alias) return;
      apiFetch(API_ENDPOINTS.workbenchSuggestJoins, {
        method: 'POST', body: { primary_dataset_id: primary.dataset_id, other_dataset_id: s.dataset_id },
      }).then((r) => {
        const top = r.suggestions[0];
        setJoins((cur) => ({ ...cur, [s.alias]: {
          primary: primary.alias, include: true, how: 'left', suggestions: r.suggestions,
          left_on: top ? top.left_on : primary.columns[0], right_on: top ? top.right_on : s.columns[0],
        } }));
      }).catch(() => {
        setJoins((cur) => ({ ...cur, [s.alias]: { primary: primary.alias, include: true, how: 'left',
          suggestions: [], left_on: primary.columns[0], right_on: s.columns[0] } }));
      });
    });
  }, [sources]); // eslint-disable-line react-hooks/exhaustive-deps

  const activeJoins = useMemo(() => sources.slice(1)
    .filter((s) => joins[s.alias] && joins[s.alias].include)
    .map((s) => ({ right: s.alias, left_on: [joins[s.alias].left_on], right_on: [joins[s.alias].right_on], how: joins[s.alias].how })),
  [sources, joins]);

  const usedSources = useMemo(() => sources.filter((s, i) => i === 0 || activeJoins.some((j) => j.right === s.alias)), [sources, activeJoins]);
  const availableCols = useMemo(() => joinedColumns(usedSources, activeJoins), [usedSources, activeJoins]);

  const spec = useMemo(() => ({
    sources: usedSources.map((s) => ({ alias: s.alias, dataset_id: s.dataset_id, label: s.label })),
    joins: activeJoins,
    filters: filters.filter((f) => f.column).map((f) => ({
      column: f.column, op: f.op,
      value: ['is_null', 'not_null'].includes(f.op) ? null
        : ['gt', 'gte', 'lt', 'lte'].includes(f.op) ? Number(f.value)
        : ['in', 'not_in'].includes(f.op) ? f.value.split(',').map((v) => v.trim()).filter(Boolean)
        : f.value,
    })),
    group_by: groupBy,
    aggregates: sums.map((c) => ({ column: c, agg: 'sum' })),
  }), [usedSources, activeJoins, filters, groupBy, sums]);

  const runPreview = async () => {
    setBusy('preview'); setError(''); setSavedMsg('');
    try {
      setResult(await apiFetch(API_ENDPOINTS.workbenchPreview, { method: 'POST', body: { spec } }));
    } catch (e) {
      setError(e.message); setResult(null);
    } finally {
      setBusy('');
    }
  };

  const download = async (format) => {
    setBusy(`export-${format}`); setError('');
    try {
      await apiDownload(API_ENDPOINTS.workbenchExport, { spec, format, filename: saveName || 'Sidwell output' });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy('');
    }
  };

  const save = async () => {
    if (!saveName.trim()) return;
    setBusy('save'); setError('');
    try {
      await apiFetch(API_ENDPOINTS.recipes, { method: 'POST', body: { name: saveName.trim(), spec } });
      setSavedMsg(`Saved "${saveName.trim()}". Next period, open Saved recipes and pick the new files.`);
      onSaved && onSaved();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy('');
    }
  };

  const unused = datasets.filter((d) => !sources.some((s) => s.dataset_id === d.id));
  const setJoin = (alias, patch) => { setJoins((cur) => ({ ...cur, [alias]: { ...cur[alias], ...patch } })); setResult(null); };
  const toggle = (list, setList, c) => { setList(list.includes(c) ? list.filter((x) => x !== c) : [...list, c]); setResult(null); };

  return (
    <div className="space-y-6">
      {/* Step 1 */}
      <section aria-labelledby="wb-step1">
        <h3 id="wb-step1" className="text-sm font-bold text-slate-900 mb-1">1. Add your files</h3>
        <p className="text-sm text-slate-600 mb-3">ERP exports, budgets, mappings, any CSV or Excel file. Sidwell identifies each one and checks it before anything is combined.</p>
        <div className="flex flex-wrap items-center gap-2">
          <label className={`${primaryBtn} cursor-pointer`}>
            {busy === 'upload' ? 'Reading files…' : 'Upload files'}
            <input type="file" multiple accept=".csv,.xlsx,.xls" className="sr-only"
              onChange={(e) => { onFiles(e.target.files); e.target.value = ''; }} disabled={busy === 'upload'} />
          </label>
          {unused.length > 0 && (
            <select className={input} value="" onChange={(e) => addExisting(e.target.value)} aria-label="Add an existing dataset">
              <option value="">Or add an existing dataset…</option>
              {unused.map((d) => <option key={d.id} value={d.id}>{d.display_name}{d.source_name ? ` (${d.source_name})` : ''}</option>)}
            </select>
          )}
        </div>
        {sources.length > 0 && (
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            {sources.map((s, i) => (
              <FileCard key={s.alias} src={s} isPrimary={i === 0}
                onMakePrimary={() => { setSources([s, ...sources.filter((x) => x !== s)]); setJoins({}); setResult(null); }}
                onRemove={() => { setSources(sources.filter((x) => x !== s)); setResult(null); }} />
            ))}
          </div>
        )}
      </section>

      {/* Step 2 */}
      {sources.length > 1 && (
        <section aria-labelledby="wb-step2">
          <h3 id="wb-step2" className="text-sm font-bold text-slate-900 mb-1">2. Connect them</h3>
          <p className="text-sm text-slate-600 mb-3">Keys are suggested from the values that actually match. Rows without a match are kept and listed, never dropped silently.</p>
          <div className="space-y-3">
            {sources.slice(1).map((s) => {
              const j = joins[s.alias];
              if (!j) return <p key={s.alias} className="text-sm text-slate-500">Finding keys for {s.label}…</p>;
              const top = j.suggestions[0];
              return (
                <div key={s.alias} className="rounded-xl border border-slate-200 p-3 space-y-2">
                  <label className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                    <input type="checkbox" checked={j.include} onChange={(e) => setJoin(s.alias, { include: e.target.checked })} />
                    Join {s.label} onto {sources[0].label}
                  </label>
                  {j.include && (
                    <div className="flex flex-wrap items-center gap-2 text-sm">
                      <select className={input} value={j.left_on} onChange={(e) => setJoin(s.alias, { left_on: e.target.value })} aria-label={`${sources[0].label} key`}>
                        {availableCols.filter((c) => !c.endsWith(`_${s.alias}`)).map((c) => <option key={c}>{c}</option>)}
                      </select>
                      <span className="text-slate-500">=</span>
                      <select className={input} value={j.right_on} onChange={(e) => setJoin(s.alias, { right_on: e.target.value })} aria-label={`${s.label} key`}>
                        {s.columns.map((c) => <option key={c}>{c}</option>)}
                      </select>
                      <select className={input} value={j.how} onChange={(e) => setJoin(s.alias, { how: e.target.value })} aria-label="Rows to keep">
                        <option value="left">Keep every {sources[0].label} row</option>
                        <option value="outer">Keep every row from both</option>
                      </select>
                    </div>
                  )}
                  {j.include && top && top.left_on === j.left_on && top.right_on === j.right_on && (
                    <p className="text-xs text-slate-600">
                      Suggested: {fmt(top.primary_values_matched_pct)}% of {sources[0].label} keys found in {s.label}
                      {!top.other_side_unique && <span className="text-rose-700"> · this key repeats in {s.label}, which will duplicate rows</span>}.
                    </p>
                  )}
                  {j.include && j.suggestions.length === 0 && (
                    <p className="text-xs text-amber-900">No column values match between these files. Pick the keys yourself, or check the files are for the same entity and period.</p>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* Step 3 */}
      {sources.length > 0 && (
        <section aria-labelledby="wb-step3">
          <h3 id="wb-step3" className="text-sm font-bold text-slate-900 mb-1">3. Shape the output <span className="font-normal text-slate-500">(optional)</span></h3>
          <div className="space-y-3">
            <div>
              <p className="text-xs font-semibold text-slate-700 mb-1">Filters</p>
              {filters.map((f, i) => (
                <div key={i} className="flex flex-wrap items-center gap-2 mb-2">
                  <select className={input} value={f.column} onChange={(e) => { const n = [...filters]; n[i] = { ...f, column: e.target.value }; setFilters(n); setResult(null); }} aria-label="Filter column">
                    <option value="">Column…</option>{availableCols.map((c) => <option key={c}>{c}</option>)}
                  </select>
                  <select className={input} value={f.op} onChange={(e) => { const n = [...filters]; n[i] = { ...f, op: e.target.value }; setFilters(n); setResult(null); }} aria-label="Filter condition">
                    <option value="eq">equals</option><option value="ne">does not equal</option>
                    <option value="in">is one of (comma separated)</option><option value="not_in">is not one of</option>
                    <option value="contains">contains</option><option value="gt">&gt;</option><option value="gte">≥</option>
                    <option value="lt">&lt;</option><option value="lte">≤</option>
                    <option value="is_null">is blank</option><option value="not_null">is not blank</option>
                  </select>
                  {!['is_null', 'not_null'].includes(f.op) && (
                    <input className={input} value={f.value} onChange={(e) => { const n = [...filters]; n[i] = { ...f, value: e.target.value }; setFilters(n); setResult(null); }} aria-label="Filter value" />
                  )}
                  <button type="button" className="text-xs text-slate-500 hover:text-rose-700" onClick={() => { setFilters(filters.filter((_, k) => k !== i)); setResult(null); }}>Remove</button>
                </div>
              ))}
              <button type="button" className="text-sm font-semibold text-blue-700 hover:underline" onClick={() => setFilters([...filters, { column: '', op: 'eq', value: '' }])}>+ Add filter</button>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <fieldset>
                <legend className="text-xs font-semibold text-slate-700 mb-1">Summarise by</legend>
                <div className="max-h-40 overflow-y-auto space-y-1 border border-slate-200 rounded-lg p-2">
                  {availableCols.map((c) => (
                    <label key={c} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={groupBy.includes(c)} onChange={() => toggle(groupBy, setGroupBy, c)} />{c}</label>
                  ))}
                </div>
              </fieldset>
              <fieldset>
                <legend className="text-xs font-semibold text-slate-700 mb-1">Values to total</legend>
                <div className="max-h-40 overflow-y-auto space-y-1 border border-slate-200 rounded-lg p-2">
                  {availableCols.map((c) => (
                    <label key={c} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={sums.includes(c)} onChange={() => toggle(sums, setSums, c)} />{c}</label>
                  ))}
                </div>
              </fieldset>
            </div>
            {groupBy.length > 0 && sums.length === 0 && <p className="text-xs text-amber-900">Pick at least one value to total.</p>}
          </div>
        </section>
      )}

      {sources.length > 0 && (
        <div className="flex flex-wrap gap-2">
          <button type="button" className={primaryBtn} onClick={runPreview} disabled={!!busy || (groupBy.length > 0 && sums.length === 0)}>
            {busy === 'preview' ? 'Checking…' : 'Preview and reconcile'}
          </button>
        </div>
      )}

      {error && <p className="text-sm text-rose-700" role="alert">{error}</p>}

      {result && (
        <section aria-labelledby="wb-step4" className="space-y-4">
          <h3 id="wb-step4" className="text-sm font-bold text-slate-900">4. Check and export</h3>
          <ResultPanel result={result} />
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className={secondaryBtn} onClick={() => download('xlsx')} disabled={!!busy}>{busy === 'export-xlsx' ? 'Preparing…' : 'Download Excel'}</button>
            <button type="button" className={secondaryBtn} onClick={() => download('csv')} disabled={!!busy}>{busy === 'export-csv' ? 'Preparing…' : 'Download CSV'}</button>
            <span className="text-xs text-slate-500">The Excel file includes the mapping log, reconciliation and join report.</span>
          </div>
          <div className="rounded-xl border border-blue-200 bg-blue-50/50 p-3 space-y-2">
            <p className="text-sm text-slate-900"><span className="font-semibold">Doing this every month?</span> Save the steps as a recipe. Next time you pick the new files and Sidwell reruns it, and stops if their structure has changed.</p>
            <div className="flex flex-wrap items-center gap-2">
              <input className={`${input} flex-1 min-w-[200px]`} placeholder="Recipe name, e.g. Monthly spend by region" value={saveName} onChange={(e) => setSaveName(e.target.value)} aria-label="Recipe name" maxLength={120} />
              <button type="button" className={primaryBtn} onClick={save} disabled={!!busy || !saveName.trim()}>{busy === 'save' ? 'Saving…' : 'Save recipe'}</button>
            </div>
            {savedMsg && <p className="text-sm text-emerald-800">{savedMsg}</p>}
          </div>
        </section>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ recipes

function RecipeRunner({ recipe, datasets, onDataChanged, onChanged }) {
  const [inputs, setInputs] = useState(() => Object.fromEntries(recipe.inputs.map((i) => [i.alias, i.last_dataset_id || ''])));
  const [period, setPeriod] = useState('');
  const [changes, setChanges] = useState(null); // {changes, changes_hash, blocking}
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [localDatasets, setLocalDatasets] = useState([]);
  const allDatasets = [...localDatasets, ...datasets.filter((d) => !localDatasets.some((l) => l.id === d.id))];

  const body = (confirmed) => ({ inputs: Object.fromEntries(Object.entries(inputs).map(([k, v]) => [k, Number(v)])),
    period_label: period || null, confirmed_changes: confirmed || null });

  const uploadFor = async (alias, file) => {
    if (!file) return;
    setBusy(`upload-${alias}`); setError('');
    const fd = new FormData();
    fd.append('files', file);
    try {
      const res = await apiUpload(API_ENDPOINTS.workbenchUpload, fd);
      const f = res.files[0];
      if (f.error) throw new Error(f.error);
      setLocalDatasets((cur) => [{ id: f.dataset_id, display_name: f.name }, ...cur]);
      setInputs((cur) => ({ ...cur, [alias]: f.dataset_id }));
      setChanges(null); setResult(null);
      onDataChanged && onDataChanged();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy('');
    }
  };

  const run = async (confirmed) => {
    setBusy('run'); setError(''); setResult(null);
    try {
      const res = await apiFetch(API_ENDPOINTS.recipeRun(recipe.id), { method: 'POST', body: body(confirmed) });
      setResult(res); setChanges(null);
      onChanged && onChanged();
    } catch (e) {
      if ((e.status === 409 || e.status === 422) && e.detail && e.detail.changes) {
        setChanges({ changes: e.detail.changes, changes_hash: e.detail.changes_hash, blocking: e.status === 422, message: e.detail.message });
      } else {
        setError(e.message);
      }
    } finally {
      setBusy('');
    }
  };

  const download = async (format) => {
    setBusy(`export-${format}`); setError('');
    try {
      await apiDownload(API_ENDPOINTS.recipeExport(recipe.id), { ...body(changes && changes.changes_hash), format });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy('');
    }
  };

  const ready = recipe.inputs.every((i) => inputs[i.alias]);

  return (
    <div className="space-y-4 pt-3 border-t border-slate-200 mt-3">
      <div className="space-y-2">
        {recipe.inputs.map((i) => (
          <div key={i.alias} className="flex flex-wrap items-center gap-2 text-sm">
            <span className="w-40 font-semibold text-slate-800 truncate" title={i.label}>{i.label}</span>
            <select className={`${input} min-w-[220px]`} value={inputs[i.alias]} aria-label={`File for ${i.label}`}
              onChange={(e) => { setInputs({ ...inputs, [i.alias]: e.target.value }); setChanges(null); setResult(null); }}>
              <option value="">Choose a dataset…</option>
              {allDatasets.map((d) => <option key={d.id} value={d.id}>{d.display_name}{d.id === i.last_dataset_id ? ' (last run)' : ''}</option>)}
            </select>
            <label className={`${secondaryBtn} cursor-pointer py-1.5`}>
              {busy === `upload-${i.alias}` ? 'Uploading…' : 'Upload new file'}
              <input type="file" accept=".csv,.xlsx,.xls" className="sr-only" onChange={(e) => { uploadFor(i.alias, e.target.files[0]); e.target.value = ''; }} />
            </label>
          </div>
        ))}
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="w-40 font-semibold text-slate-800">Period</span>
          <input className={input} placeholder="e.g. 2026-10" value={period} onChange={(e) => setPeriod(e.target.value)} maxLength={40} aria-label="Period label" />
        </div>
      </div>
      <button type="button" className={primaryBtn} onClick={() => run()} disabled={!ready || !!busy}>{busy === 'run' ? 'Running…' : 'Run recipe'}</button>

      {changes && (
        <div className={`rounded-xl border p-3 space-y-2 ${changes.blocking ? 'border-rose-200 bg-rose-50/60' : 'border-amber-200 bg-amber-50/60'}`} role="alert">
          <p className="text-sm font-semibold text-slate-900">{changes.message}</p>
          <ChangesList changes={changes.changes} />
          {!changes.blocking && (
            <button type="button" className={primaryBtn} onClick={() => run(changes.changes_hash)} disabled={!!busy}>I've reviewed these changes, run anyway</button>
          )}
        </div>
      )}
      {error && <p className="text-sm text-rose-700" role="alert">{error}</p>}
      {result && (
        <div className="space-y-3">
          <ResultPanel result={result} />
          <div className="flex flex-wrap gap-2">
            <button type="button" className={secondaryBtn} onClick={() => download('xlsx')} disabled={!!busy}>Download Excel</button>
            <button type="button" className={secondaryBtn} onClick={() => download('csv')} disabled={!!busy}>Download CSV</button>
          </div>
        </div>
      )}
    </div>
  );
}

function RecipeList({ recipes, datasets, onDataChanged, onChanged, onNew }) {
  const [openId, setOpenId] = useState(null);
  const remove = async (r) => {
    if (!window.confirm(`Delete the recipe "${r.name}"? Its run history is kept.`)) return;
    await apiFetch(API_ENDPOINTS.recipeById(r.id), { method: 'DELETE' });
    onChanged();
  };
  if (!recipes.length) {
    return (
      <div className="rounded-xl border border-dashed border-slate-300 p-6 text-center">
        <p className="text-sm text-slate-700">No saved recipes yet. Build a workflow once, then save it to rerun next period.</p>
        <button type="button" className={`${primaryBtn} mt-3`} onClick={onNew}>Build a workflow</button>
      </div>
    );
  }
  return (
    <ul className="space-y-3">
      {recipes.map((r) => (
        <li key={r.id} className="rounded-xl border border-slate-200 p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <p className="font-semibold text-slate-900">{r.name}</p>
              <p className="text-xs text-slate-600">
                Inputs: {r.inputs.map((i) => i.label).join(', ')}
                {r.last_run ? ` · Last run ${r.last_run.period ? `for ${r.last_run.period} ` : ''}${r.last_run.status.replace('_', ' ')}` : ' · Not run yet'}
              </p>
            </div>
            <div className="flex gap-2">
              <button type="button" className={openId === r.id ? secondaryBtn : primaryBtn} onClick={() => setOpenId(openId === r.id ? null : r.id)} aria-expanded={openId === r.id}>
                {openId === r.id ? 'Close' : 'Run for a new period'}
              </button>
              <button type="button" className={`${btn} text-slate-500 hover:text-rose-700`} onClick={() => remove(r)}>Delete</button>
            </div>
          </div>
          {openId === r.id && <RecipeRunner recipe={r} datasets={datasets} onDataChanged={onDataChanged} onChanged={onChanged} />}
        </li>
      ))}
    </ul>
  );
}

export default function WorkflowsView({ datasets = [], onDataChanged, initialTab = 'new' }) {
  const [tab, setTab] = useState(initialTab);
  const [recipes, setRecipes] = useState([]);
  const [builderKey, setBuilderKey] = useState(0);

  const loadRecipes = useCallback(async () => {
    try { setRecipes((await apiFetch(API_ENDPOINTS.recipes)).recipes || []); } catch { /* offline */ }
  }, []);
  useEffect(() => { loadRecipes(); }, [loadRecipes]);
  useEffect(() => { setTab(initialTab); }, [initialTab]);

  const tabCls = (t) => `px-3 py-2 text-sm font-semibold border-b-2 -mb-px ${tab === t ? 'border-blue-600 text-blue-700' : 'border-transparent text-slate-600 hover:text-slate-900'}`;

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="max-w-4xl mx-auto px-4 sm:px-6 py-6 sm:py-8">
        <h2 className="text-xl font-bold text-slate-900">Workflows</h2>
        <p className="text-sm text-slate-600 mt-1">Combine exports, budgets and mappings, check that everything ties, and download it ready to use. Save the steps once and rerun them next period.</p>
        <div className="flex gap-2 border-b border-slate-200 mt-5 mb-5" role="tablist">
          <button type="button" role="tab" aria-selected={tab === 'new'} className={tabCls('new')} onClick={() => setTab('new')}>New workflow</button>
          <button type="button" role="tab" aria-selected={tab === 'recipes'} className={tabCls('recipes')} onClick={() => setTab('recipes')}>
            Saved recipes{recipes.length > 0 && <span className="ml-1 text-slate-500 font-normal">({recipes.length})</span>}
          </button>
          {tab === 'new' && (
            <button type="button" className="ml-auto text-sm text-slate-600 hover:text-slate-900" onClick={() => setBuilderKey((k) => k + 1)}>Start over</button>
          )}
        </div>
        {tab === 'new' ? (
          <Builder key={builderKey} datasets={datasets} onDataChanged={onDataChanged} onSaved={loadRecipes} />
        ) : (
          <RecipeList recipes={recipes} datasets={datasets} onDataChanged={onDataChanged} onChanged={loadRecipes} onNew={() => setTab('new')} />
        )}
      </div>
    </div>
  );
}
