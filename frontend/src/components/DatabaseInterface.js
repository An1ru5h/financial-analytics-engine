import React, { useState, useEffect, useCallback } from 'react';
import { API_ENDPOINTS, apiFetch, apiUpload } from '../config/api';
import { DataCloudIcon, getConnectorLogo } from './DataCloudIcons';
import ConnectorsHub from './connectors/ConnectorsHub';

const SOURCE_KINDS = [
  { value: 'postgres', label: 'PostgreSQL', port: 5432 },
  { value: 'mysql', label: 'MySQL', port: 3306 },
];

const ROLES = ['dimension', 'measure', 'date', 'identifier', 'target', 'ignore'];

const EMPTY_FORM = {
  name: '',
  kind: 'postgres',
  host: '',
  port: 5432,
  database: '',
  schema_name: '',
  username: '',
  password: '',
};

const StatusBadge = ({ status }) => {
  const map = {
    connected: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    error: 'bg-rose-50 text-rose-700 border-rose-200',
    unverified: 'bg-slate-100 text-slate-600 border-slate-200',
  };
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold border ${map[status] || map.unverified}`}>
      <span className={`w-1.5 h-1.5 rounded-full mr-1 ${status === 'connected' ? 'bg-emerald-500' : status === 'error' ? 'bg-rose-500' : 'bg-slate-400'}`} />
      {status || 'unverified'}
    </span>
  );
};

const Toast = ({ toast }) =>
  toast ? (
    <div className={`fixed top-4 right-4 z-50 px-4 py-2.5 rounded-xl shadow-lg border text-xs font-semibold flex items-center gap-2 ${toast.type === 'error' ? 'bg-rose-50 text-rose-800 border-rose-200' : 'bg-emerald-50 text-emerald-800 border-emerald-200'}`}>
      <span>{toast.type === 'error' ? '⚠️' : '✓'}</span>
      <span>{toast.text}</span>
    </div>
  ) : null;

const DatabaseInterface = ({
  isMobile = false,
  user = null,
  authReady = true,
  onRequestSignIn,
  onNavigateToChat,
  onOpenClose,
  onDataChanged,
  // Incremented by App's activity poll whenever a scheduled sync replaces
  // rows, so the preview below refetches instead of showing the last sync's.
  dataVersion = 0,
  oauthResult = null,
  onOAuthResultHandled,
}) => {
  // Connectors (QuickBooks, Slack, databases, files) is the default tab; the
  // older Sources tab still manages raw Postgres/MySQL connections.
  const [activeTab, setActiveTab] = useState('connectors');
  const [sources, setSources] = useState([]);
  const [datasets, setDatasets] = useState([]);
  const [toast, setToast] = useState(null);
  const [loading, setLoading] = useState(false);

  const notify = (text, type = 'success') => {
    setToast({ text, type });
    setTimeout(() => setToast(null), 3500);
  };

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const [s, d] = await Promise.all([
        apiFetch(API_ENDPOINTS.sources),
        apiFetch(API_ENDPOINTS.datasets),
      ]);
      setSources(s || []);
      setDatasets(d || []);
    } catch (e) {
      if (e.status !== 401) notify(e.isNetworkError ? e.message : `Could not load data: ${e.message}`, 'error');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const afterMutation = async () => {
    await refresh();
    if (onDataChanged) onDataChanged();
  };

  // ---- Add source modal ------------------------------------------------
  const [showAdd, setShowAdd] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [testResult, setTestResult] = useState(null);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!showAdd) return;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') setShowAdd(false);
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [showAdd]);

  const setField = (k, v) => setForm((f) => ({ ...f, [k]: v }));
  const configPayload = () => ({
    host: form.host,
    port: Number(form.port) || undefined,
    database: form.database,
    schema_name: form.schema_name || undefined,
    username: form.username || undefined,
  });

  const runTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await apiFetch(API_ENDPOINTS.testSource, {
        method: 'POST',
        body: { kind: form.kind, config: configPayload(), password: form.password || null },
      });
      setTestResult(res);
    } catch (e) {
      setTestResult({ success: false, message: e.message });
    } finally {
      setTesting(false);
    }
  };

  const saveSource = async () => {
    setSaving(true);
    try {
      const res = await apiFetch(API_ENDPOINTS.sources, {
        method: 'POST',
        body: {
          name: form.name || `${form.kind} source`,
          kind: form.kind,
          config: configPayload(),
          password: form.password || null,
        },
      });
      const ok = res.test_result ? res.test_result.success : res.status === 'connected';
      notify(
        ok ? `Connected '${res.name}'.` : `Saved '${res.name}' — connection failed, check credentials.`,
        ok ? 'success' : 'error'
      );
      setShowAdd(false);
      setForm(EMPTY_FORM);
      setTestResult(null);
      afterMutation();
    } catch (e) {
      notify(e.message, 'error');
    } finally {
      setSaving(false);
    }
  };

  const deleteSource = async (src) => {
    if (!window.confirm(`Disconnect and remove '${src.name}'? Its datasets will also be removed.`)) return;
    try {
      await apiFetch(API_ENDPOINTS.sourceById(src.id), { method: 'DELETE' });
      notify(`Removed '${src.name}'.`);
      afterMutation();
    } catch (e) {
      notify(e.message, 'error');
    }
  };

  const retestSource = async (src) => {
    try {
      const res = await apiFetch(API_ENDPOINTS.sourceTest(src.id), { method: 'POST' });
      notify(
        res.success ? `'${src.name}' is reachable (${res.latency_ms}ms).` : `'${src.name}': ${res.message}`,
        res.success ? 'success' : 'error'
      );
      refresh();
    } catch (e) {
      notify(e.message, 'error');
    }
  };

  // ---- Register dataset ----------------------------------------------
  const [regSourceId, setRegSourceId] = useState('');
  const [sourceTables, setSourceTables] = useState([]);
  const [regTable, setRegTable] = useState('');
  const [regName, setRegName] = useState('');
  const [regBusy, setRegBusy] = useState(false);

  useEffect(() => {
    setSourceTables([]);
    setRegTable('');
    if (!regSourceId) return;
    apiFetch(API_ENDPOINTS.sourceTables(regSourceId))
      .then((t) => setSourceTables(t || []))
      .catch((e) => notify(`Introspection failed: ${e.message}`, 'error'));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [regSourceId]);

  // ---- Dataset field mapping ----------------------------------------
  const [selectedDatasetId, setSelectedDatasetId] = useState(null);
  const [fieldDraft, setFieldDraft] = useState(null);
  const selectedDataset = datasets.find((d) => d.id === selectedDatasetId) || null;
  const isSampleDataset = selectedDataset && selectedDataset.source_kind === 'sample';

  useEffect(() => {
    setFieldDraft(selectedDataset ? selectedDataset.columns.map((c) => ({ ...c })) : null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedDatasetId, datasets]);

  const registerDataset = async () => {
    if (!regSourceId || !regTable) return;
    setRegBusy(true);
    try {
      const ds = await apiFetch(API_ENDPOINTS.datasets, {
        method: 'POST',
        body: {
          data_source_id: Number(regSourceId),
          physical_name: regTable,
          display_name: regName || undefined,
        },
      });
      notify(`Registered dataset '${ds.display_name}'.`);
      setRegTable('');
      setRegName('');
      setSelectedDatasetId(ds.id);
      afterMutation();
    } catch (e) {
      notify(e.message, 'error');
    } finally {
      setRegBusy(false);
    }
  };

  const MAX_UPLOAD_BYTES = 25 * 1024 * 1024; // matches backend MAX_UPLOAD_BYTES default
  const [uploadBusy, setUploadBusy] = useState(false);
  const handleUpload = async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!file) return;

    if (!/\.(csv|xlsx|xls)$/i.test(file.name)) {
      notify('Unsupported file type — please upload a .csv, .xlsx or .xls file.', 'error');
      return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      notify(`File too large — max ${MAX_UPLOAD_BYTES / (1024 * 1024)}MB.`, 'error');
      return;
    }

    setUploadBusy(true);
    try {
      const res = await apiUpload(API_ENDPOINTS.uploadDataset, (() => {
        const fd = new FormData();
        fd.append('file', file);
        fd.append('name', file.name.replace(/\.[^.]+$/, ''));
        return fd;
      })());
      notify(`Loaded ${res.rows_loaded} rows into a new dataset.`);
      setSelectedDatasetId(res.dataset_id);
      afterMutation();
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setUploadBusy(false);
    }
  };

  const saveMapping = async () => {
    try {
      await apiFetch(API_ENDPOINTS.datasetFields(selectedDatasetId), {
        method: 'PUT',
        body: {
          fields: fieldDraft.map((f) => ({
            name: f.name,
            semantic_role: f.semantic_role,
            display_name: f.display_name,
          })),
        },
      });
      notify('Semantic mapping saved.');
      afterMutation();
    } catch (e) {
      notify(e.message, 'error');
    }
  };

  const deleteDataset = async (ds) => {
    if (!window.confirm(`Remove dataset '${ds.display_name}'?`)) return;
    try {
      await apiFetch(API_ENDPOINTS.datasetById(ds.id), { method: 'DELETE' });
      notify(`Removed '${ds.display_name}'.`);
      if (selectedDatasetId === ds.id) setSelectedDatasetId(null);
      afterMutation();
    } catch (e) {
      notify(e.message, 'error');
    }
  };

  const askInChat = (ds) => {
    const measure = (ds.columns.find((c) => c.semantic_role === 'measure') || {}).name || 'the key metric';
    const dim = (ds.columns.find((c) => c.semantic_role === 'dimension') || {}).name;
    const prompt = dim
      ? `Give me a breakdown of ${measure} by ${dim} for ${ds.display_name}, and call out the largest contributors.`
      : `Summarise ${measure} in ${ds.display_name}.`;
    if (onNavigateToChat) onNavigateToChat(prompt, ds.id);
  };

  // ---- Preview -----------------------------------------------------
  const [previewId, setPreviewId] = useState(null);
  const [previewRows, setPreviewRows] = useState([]);
  const [previewBusy, setPreviewBusy] = useState(false);

  // dataVersion is in the deps because a scheduled sync replaces the rows
  // this preview is showing. Without it the effect never re-ran, so the panel
  // kept displaying the previous sync's rows indefinitely -- a cosmetic nit at
  // a daily cadence and wrong data at a 15-minute one. The rows are cleared
  // first so a slow refetch shows nothing rather than the old numbers.
  useEffect(() => {
    if (!previewId) {
      setPreviewRows([]);
      return;
    }
    setPreviewRows([]);
    setPreviewBusy(true);
    apiFetch(API_ENDPOINTS.datasetPreview(previewId, 50))
      .then((rows) => setPreviewRows(rows || []))
      .catch((e) => notify(`Preview failed: ${e.message}`, 'error'))
      .finally(() => setPreviewBusy(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [previewId, dataVersion]);

  const realSources = sources.filter((s) => s.kind !== 'sample');

  // ===================================================================
  if (!authReady) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center h-full bg-slate-50 p-8">
        <div className="w-14 h-14 rounded-2xl bg-slate-200 animate-pulse mb-4" />
        <div className="h-4 w-48 rounded bg-slate-200 animate-pulse mb-2" />
        <div className="h-3 w-64 rounded bg-slate-200 animate-pulse" />
      </div>
    );
  }

  return (
    <div className="flex-1 flex flex-col h-full bg-slate-50 overflow-hidden font-sans relative">
      <Toast toast={toast} />

      {/* Header */}
      <div className="bg-white border-b border-slate-200 px-4 sm:px-8 py-3.5 shrink-0">
        <div className="max-w-6xl mx-auto flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-blue-50 border border-blue-200 flex items-center justify-center shrink-0">
              <DataCloudIcon size={24} />
            </div>
            <div>
              <h2 className="text-lg font-bold text-slate-900 tracking-tight">Company Data Cloud</h2>
              <p className="text-xs text-slate-500">
                Connect your databases, map their meaning, and query them in natural language. Aggregation is pushed into the source &mdash; only summarised results come back.
              </p>
            </div>
          </div>
          <button onClick={refresh} className="px-3 py-1.5 text-xs font-semibold text-slate-700 bg-slate-100 hover:bg-slate-200 border border-slate-200 rounded-lg">
            {loading ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>

        <div className="max-w-6xl mx-auto mt-3 flex items-center gap-1 border-t border-slate-100 pt-2.5">
          {[
            ['connectors', 'Connectors'],
            ['sources', `Data Sources (${sources.length})`],
            ['datasets', `Datasets (${datasets.length})`],
            ['preview', 'Preview'],
          ].map(([key, label]) => (
            <button
              key={key}
              onClick={() => setActiveTab(key)}
              className={`px-3 py-1.5 text-xs font-medium rounded-lg transition-all ${activeTab === key ? 'bg-blue-600 text-white font-bold' : 'text-slate-600 hover:bg-slate-100'}`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-y-auto p-4 sm:p-8">
        <div className="max-w-6xl mx-auto space-y-6">

          {/* ---------------- CONNECTORS ---------------- */}
          {activeTab === 'connectors' && (
            <ConnectorsHub
              user={user}
              authReady={authReady}
              onRequestSignIn={onRequestSignIn}
              onDataChanged={() => {
                refresh();
                if (onDataChanged) onDataChanged();
              }}
              oauthResult={oauthResult}
              onOpenClose={onOpenClose}
              onOAuthResultHandled={onOAuthResultHandled}
            />
          )}

          {/* ---------------- SOURCES ---------------- */}
          {activeTab === 'sources' && (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="font-bold text-slate-900 text-sm">Connected sources</h3>
                <button
                  onClick={() => { setShowAdd(true); setForm(EMPTY_FORM); setTestResult(null); }}
                  className="px-3.5 py-2 text-xs font-semibold bg-blue-600 hover:bg-blue-700 text-white rounded-lg"
                >
                  + Add Data Source
                </button>
              </div>

              {loading && sources.length === 0 && (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                  {[0, 1, 2].map((i) => (
                    <div key={i} className="bg-white border border-slate-200 rounded-2xl p-5 h-32 animate-pulse" />
                  ))}
                </div>
              )}

              {!loading && sources.length === 0 && (
                <div className="bg-white border border-dashed border-slate-300 rounded-2xl p-10 text-center">
                  <p className="text-sm font-semibold text-slate-700">No data sources yet</p>
                  <p className="text-xs text-slate-500 mt-1">Add a PostgreSQL or MySQL connection to get started.</p>
                </div>
              )}

              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                {sources.map((s) => (
                  <div key={s.id} className="bg-white border border-slate-200 rounded-2xl p-5 shadow-xs space-y-3">
                    <div className="flex items-start justify-between">
                      <div className="w-10 h-10 rounded-xl bg-slate-50 border border-slate-200 flex items-center justify-center">
                        {getConnectorLogo(s.kind === 'postgres' ? 'PostgreSQL' : s.kind === 'mysql' ? 'MySQL' : 'Custom', 24)}
                      </div>
                      <StatusBadge status={s.status} />
                    </div>
                    <div>
                      <h4 className="font-bold text-slate-900 text-sm truncate">{s.name}</h4>
                      <p className="text-[11px] text-slate-500 font-mono truncate">
                        {s.built_in ? 'built-in sample dataset' : `${s.host || '—'} / ${s.database || '—'}`}
                      </p>
                      {s.status_detail && s.status === 'error' && (
                        <p className="text-[11px] text-rose-600 mt-1 line-clamp-2">{s.status_detail}</p>
                      )}
                    </div>
                    <div className="pt-3 border-t border-slate-100 flex items-center justify-between text-xs">
                      <span className="text-slate-500">{s.dataset_count} dataset{s.dataset_count === 1 ? '' : 's'}</span>
                      {!s.built_in && (
                        <div className="flex items-center gap-2">
                          <button onClick={() => retestSource(s)} className="text-blue-600 hover:text-blue-700 font-semibold">Test</button>
                          <button onClick={() => deleteSource(s)} className="text-rose-500 hover:text-rose-700 font-semibold">Remove</button>
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* ---------------- DATASETS ---------------- */}
          {activeTab === 'datasets' && (
            <div className="space-y-6">
              <div className="bg-white border border-slate-200 rounded-2xl p-5 shadow-xs flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <h3 className="font-bold text-slate-900 text-sm">Upload a spreadsheet</h3>
                  <p className="text-xs text-slate-500">CSV or XLSX &mdash; loaded into Sidwell as a queryable dataset.</p>
                </div>
                <label className={`px-3 py-2 text-xs font-semibold rounded-lg cursor-pointer focus-within:ring-2 focus-within:ring-blue-500 focus-within:ring-offset-1 ${uploadBusy ? 'bg-slate-200 text-slate-500' : 'bg-slate-800 hover:bg-slate-900 text-white'}`}>
                  {uploadBusy ? 'Loading…' : 'Choose file'}
                  {/* sr-only (not `hidden`) so the control stays keyboard-focusable */}
                  <input type="file" accept=".csv,.xlsx,.xls" className="sr-only" onChange={handleUpload} disabled={uploadBusy} aria-label="Upload CSV or XLSX file" />
                </label>
              </div>

              <div className="bg-white border border-slate-200 rounded-2xl p-5 shadow-xs">
                <h3 className="font-bold text-slate-900 text-sm mb-3">Register a table as a dataset</h3>
                {realSources.length === 0 ? (
                  <p className="text-xs text-slate-500">Add a PostgreSQL or MySQL source first (Data Sources tab).</p>
                ) : (
                  <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-end">
                    <label className="text-xs font-semibold text-slate-600 space-y-1">
                      <span>Source</span>
                      <select value={regSourceId} onChange={(e) => setRegSourceId(e.target.value)} className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-xs">
                        <option value="">Select…</option>
                        {realSources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                      </select>
                    </label>
                    <label className="text-xs font-semibold text-slate-600 space-y-1">
                      <span>Table</span>
                      <select value={regTable} onChange={(e) => setRegTable(e.target.value)} disabled={!sourceTables.length} className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-xs disabled:bg-slate-50">
                        <option value="">{regSourceId ? (sourceTables.length ? 'Select…' : 'No tables found') : 'Pick a source'}</option>
                        {sourceTables.map((t) => (
                          <option key={t.name} value={t.name} disabled={t.registered}>
                            {t.name}{t.registered ? ' (registered)' : ''}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="text-xs font-semibold text-slate-600 space-y-1">
                      <span>Display name (optional)</span>
                      <input value={regName} onChange={(e) => setRegName(e.target.value)} className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-xs" placeholder={regTable} />
                    </label>
                    <button onClick={registerDataset} disabled={!regTable || regBusy} className="px-3 py-2 text-xs font-semibold bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white rounded-lg">
                      {regBusy ? 'Registering…' : 'Register + introspect'}
                    </button>
                  </div>
                )}
              </div>

              {!loading && datasets.length === 0 && (
                <p className="text-xs text-slate-400 italic">No datasets registered yet — upload a spreadsheet or register a table above.</p>
              )}

              <div className="flex flex-wrap gap-2">
                {datasets.map((d) => (
                  <button
                    key={d.id}
                    onClick={() => setSelectedDatasetId(d.id)}
                    className={`px-3 py-2 rounded-xl border text-xs font-medium flex items-center gap-2 ${selectedDatasetId === d.id ? 'bg-blue-600 text-white border-blue-600' : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'}`}
                  >
                    <span>{d.display_name}</span>
                    <span className={`px-1.5 rounded-full text-[10px] ${selectedDatasetId === d.id ? 'bg-blue-500' : 'bg-slate-100 text-slate-600'}`}>{d.source_name}</span>
                  </button>
                ))}
              </div>

              {selectedDataset && fieldDraft && (
                <div className="bg-white border border-slate-200 rounded-2xl shadow-xs overflow-hidden">
                  <div className="bg-slate-50/80 px-6 py-4 border-b border-slate-200 flex flex-col md:flex-row md:items-center justify-between gap-3">
                    <div>
                      <h3 className="font-bold text-slate-900 text-sm">{selectedDataset.display_name}</h3>
                      <p className="text-xs text-slate-500 font-mono">{selectedDataset.source_name} · {selectedDataset.physical_name}</p>
                    </div>
                    <div className="flex items-center gap-2">
                      <button onClick={() => askInChat(selectedDataset)} className="px-3 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-semibold">✨ Analyze in Chat</button>
                      {!isSampleDataset && (
                        <>
                          <button onClick={saveMapping} className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-xs font-semibold">Save mapping</button>
                          <button onClick={() => deleteDataset(selectedDataset)} className="px-3 py-1.5 bg-rose-50 border border-rose-200 text-rose-700 rounded-lg text-xs font-semibold">Remove</button>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead className="bg-slate-50 text-slate-500">
                        <tr>
                          <th className="text-left px-6 py-2 font-semibold">Column</th>
                          <th className="text-left px-4 py-2 font-semibold">Type</th>
                          <th className="text-left px-4 py-2 font-semibold">Semantic role</th>
                        </tr>
                      </thead>
                      <tbody>
                        {fieldDraft.map((f, i) => (
                          <tr key={f.name} className="border-t border-slate-100">
                            <td className="px-6 py-2 font-mono text-slate-800">{f.name}</td>
                            <td className="px-4 py-2 text-slate-500">{f.data_type}</td>
                            <td className="px-4 py-2">
                              <select
                                value={f.semantic_role}
                                disabled={isSampleDataset}
                                onChange={(e) => setFieldDraft((d) => d.map((x, j) => (j === i ? { ...x, semantic_role: e.target.value } : x)))}
                                className="border border-slate-200 rounded-lg px-2 py-1 text-xs disabled:bg-slate-50 disabled:text-slate-400"
                              >
                                {ROLES.map((r) => <option key={r} value={r}>{r}</option>)}
                              </select>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {isSampleDataset && (
                    <p className="px-6 py-3 text-[11px] text-slate-400 border-t border-slate-100">Built-in sample dataset &mdash; roles are fixed.</p>
                  )}
                </div>
              )}
            </div>
          )}

          {/* ---------------- PREVIEW ---------------- */}
          {activeTab === 'preview' && (
            <div className="space-y-4">
              {datasets.length === 0 ? (
                <p className="text-xs text-slate-400 italic">No datasets registered yet — add one from the Datasets tab first.</p>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {datasets.map((d) => (
                    <button
                      key={d.id}
                      onClick={() => setPreviewId(d.id)}
                      className={`px-3 py-2 rounded-xl border text-xs font-medium ${previewId === d.id ? 'bg-blue-600 text-white border-blue-600' : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'}`}
                    >
                      {d.display_name}
                    </button>
                  ))}
                </div>
              )}

              {!previewId && datasets.length > 0 && (
                <p className="text-xs text-slate-400 italic">Pick a dataset above to preview its rows.</p>
              )}

              {previewBusy && <p className="text-xs text-slate-500">Running SELECT &hellip; LIMIT 50 against the source&hellip;</p>}

              {!previewBusy && previewId && previewRows.length > 0 && (() => {
                const columns = Object.keys(previewRows[0]);
                return (
                  <div className="bg-white border border-slate-200 rounded-2xl shadow-xs overflow-x-auto">
                    <table className="w-full text-xs">
                      <thead className="bg-slate-50 text-slate-500">
                        <tr>
                          {columns.map((k) => (
                            <th key={k} className="text-left px-4 py-2 font-semibold whitespace-nowrap">{k}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {previewRows.map((row, i) => (
                          <tr key={i} className="border-t border-slate-100">
                            {columns.map((k) => (
                              <td key={k} className="px-4 py-2 whitespace-nowrap text-slate-700">{String(row[k])}</td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                );
              })()}

              {!previewBusy && previewId && previewRows.length === 0 && (
                <p className="text-xs text-slate-500">No rows returned.</p>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Add source modal */}
      {showAdd && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
          onClick={() => setShowAdd(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="add-source-title"
            className="bg-white rounded-2xl shadow-xl w-full max-w-lg p-6 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 id="add-source-title" className="font-bold text-slate-900">Connect a database</h3>
              <button onClick={() => setShowAdd(false)} aria-label="Close" className="text-slate-400 hover:text-slate-700">✕</button>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <label className="text-xs font-semibold text-slate-600 space-y-1 col-span-2">
                <span>Friendly name</span>
                <input value={form.name} onChange={(e) => setField('name', e.target.value)} className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-sm" placeholder="Production analytics DB" />
              </label>
              <label className="text-xs font-semibold text-slate-600 space-y-1">
                <span>Engine</span>
                <select
                  value={form.kind}
                  onChange={(e) => {
                    const k = e.target.value;
                    const kd = SOURCE_KINDS.find((x) => x.value === k);
                    setForm((f) => ({ ...f, kind: k, port: kd ? kd.port : f.port }));
                  }}
                  className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-sm"
                >
                  {SOURCE_KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
                </select>
              </label>
              <label className="text-xs font-semibold text-slate-600 space-y-1">
                <span>Port</span>
                <input type="number" min="1" max="65535" value={form.port} onChange={(e) => setField('port', e.target.value)} className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-sm" />
              </label>
              <label className="text-xs font-semibold text-slate-600 space-y-1 col-span-2">
                <span>Host</span>
                <input value={form.host} onChange={(e) => setField('host', e.target.value)} className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-sm" placeholder="db.internal.company.com" />
              </label>
              <label className="text-xs font-semibold text-slate-600 space-y-1">
                <span>Database</span>
                <input value={form.database} onChange={(e) => setField('database', e.target.value)} className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-sm" />
              </label>
              <label className="text-xs font-semibold text-slate-600 space-y-1">
                <span>Schema (optional)</span>
                <input value={form.schema_name} onChange={(e) => setField('schema_name', e.target.value)} className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-sm" placeholder="public" />
              </label>
              <label className="text-xs font-semibold text-slate-600 space-y-1">
                <span>Username</span>
                <input value={form.username} onChange={(e) => setField('username', e.target.value)} className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-sm" />
              </label>
              <label className="text-xs font-semibold text-slate-600 space-y-1">
                <span>Password</span>
                <input type="password" value={form.password} onChange={(e) => setField('password', e.target.value)} className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-sm" />
              </label>
            </div>

            <p className="text-[11px] text-slate-400">
              Use a read-only role. The password is encrypted at rest and never returned to the browser.
            </p>

            {testResult && (
              <div className={`text-xs rounded-lg p-3 border ${testResult.success ? 'bg-emerald-50 border-emerald-200 text-emerald-800' : 'bg-rose-50 border-rose-200 text-rose-800'}`}>
                {testResult.success ? `✓ ${testResult.message}` : `✗ ${testResult.message}`}
                {testResult.success && testResult.latency_ms != null && <span className="ml-1 font-mono">({testResult.latency_ms}ms)</span>}
              </div>
            )}

            <div className="flex items-center justify-end gap-2 pt-1">
              <button onClick={runTest} disabled={testing || !form.host || !form.database} className="px-3 py-2 text-xs font-semibold bg-slate-100 hover:bg-slate-200 disabled:opacity-50 rounded-lg">
                {testing ? 'Testing…' : 'Test connection'}
              </button>
              <button onClick={saveSource} disabled={saving || !form.host || !form.database} className="px-4 py-2 text-xs font-semibold bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white rounded-lg">
                {saving ? 'Saving…' : 'Save source'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default DatabaseInterface;
