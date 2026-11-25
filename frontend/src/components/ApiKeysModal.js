import React, { useCallback, useEffect, useState } from 'react';
import { API_ENDPOINTS, apiFetch } from '../config/api';

const SCOPE_LABELS = {
  'close:read': 'Read closes, variances and evidence packs',
  'close:run': 'Open periods and run the close',
  'files:write': 'Upload ledger exports and close inputs',
};

const EXPIRY = [['', 'Never'], ['30', '30 days'], ['90', '90 days'], ['365', '1 year']];

function when(iso) {
  if (!iso) return null;
  return new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

/**
 * Owners create and revoke keys for the public API (/v1). A new key's secret is
 * shown once, here, and never again.
 */
export default function ApiKeysModal({ isOpen, onClose }) {
  const [keys, setKeys] = useState(null);
  const [name, setName] = useState('');
  const [scopes, setScopes] = useState(['close:read']);
  const [expiry, setExpiry] = useState('90');
  const [created, setCreated] = useState(null);
  const [copied, setCopied] = useState(false);
  const [confirming, setConfirming] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const load = useCallback(() => apiFetch(API_ENDPOINTS.apiKeys).then(setKeys).catch((e) => setError(e.message)), []);
  useEffect(() => { if (isOpen) load(); }, [isOpen, load]);
  useEffect(() => {
    if (!isOpen) return undefined;
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const close = () => { setCreated(null); setCopied(false); setConfirming(null); setError(null); onClose(); };
  const toggle = (s) => setScopes((cur) => (cur.includes(s) ? cur.filter((x) => x !== s) : [...cur, s]));

  const create = async (e) => {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const body = { name: name.trim(), scopes, ...(expiry ? { expires_in_days: Number(expiry) } : {}) };
      const key = await apiFetch(API_ENDPOINTS.apiKeys, { method: 'POST', body });
      setCreated(key); setName(''); setCopied(false);
      load();
    } catch (x) {
      setError(x.message);
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (id) => {
    setBusy(true); setError(null);
    try {
      await apiFetch(API_ENDPOINTS.apiKeyById(id), { method: 'DELETE' });
      setConfirming(null);
      if (created?.id === id) setCreated(null);
      load();
    } catch (x) {
      setError(x.message);
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    try { await navigator.clipboard.writeText(created.secret); setCopied(true); } catch { /* select it by hand */ }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start md:items-center justify-center p-3 md:p-6 bg-slate-900/50 overflow-y-auto"
      onMouseDown={(e) => { if (e.target === e.currentTarget) close(); }}>
      <div role="dialog" aria-modal="true" aria-labelledby="api-keys-h"
        className="w-full max-w-2xl bg-white rounded-2xl shadow-xl border border-slate-200 my-6">
        <div className="px-6 py-4 border-b border-slate-200 flex items-start justify-between gap-4">
          <div>
            <h2 id="api-keys-h" className="text-lg font-semibold text-slate-900">API keys</h2>
            <p className="text-xs text-slate-600 mt-1 max-w-lg">
              Let your own systems open and run closes and read the results through Sidwell's API. A key acts with
              your permissions, limited to what you tick. Approving a close always stays in the app.{' '}
              <a href={API_ENDPOINTS.publicApiDocs} target="_blank" rel="noreferrer" className="font-semibold text-blue-700 hover:text-blue-900">
                API reference
              </a>
            </p>
          </div>
          <button type="button" onClick={close} aria-label="Close" className="text-slate-500 hover:text-slate-900 text-xl leading-none px-1">×</button>
        </div>

        <div className="px-6 py-5 space-y-5">
          {created && (
            <section aria-label="New key" className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 space-y-2">
              <p className="text-sm font-semibold text-emerald-900">Copy “{created.name}” now. It won’t be shown again.</p>
              <div className="flex gap-2">
                <input readOnly value={created.secret} aria-label="New API key" onFocus={(e) => e.target.select()}
                  className="flex-1 min-w-0 font-mono text-xs border border-emerald-300 rounded-lg px-3 py-2 bg-white text-slate-900" />
                <button type="button" onClick={copy}
                  className="text-xs font-semibold px-3 py-2 rounded-lg bg-slate-900 text-white hover:bg-slate-700">
                  {copied ? 'Copied' : 'Copy'}
                </button>
              </div>
              <p className="text-xs text-emerald-900">Store it in your secrets manager. If it leaks, revoke it below and make a new one.</p>
            </section>
          )}

          <form onSubmit={create} className="space-y-3">
            <h3 className="text-sm font-semibold text-slate-900">New key</h3>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <label className="sm:col-span-2 text-xs text-slate-600 space-y-1">
                <span className="block font-semibold">Name</span>
                <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. NetSuite month-end sync" maxLength={80}
                  className="w-full text-sm border border-slate-300 rounded-lg px-3 py-2 bg-white text-slate-900" />
              </label>
              <label className="text-xs text-slate-600 space-y-1">
                <span className="block font-semibold">Expires</span>
                <select value={expiry} onChange={(e) => setExpiry(e.target.value)}
                  className="w-full text-sm border border-slate-300 rounded-lg px-3 py-2 bg-white text-slate-900">
                  {EXPIRY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
              </label>
            </div>
            <fieldset className="space-y-1.5">
              <legend className="text-xs font-semibold text-slate-600 mb-1">What it can do</legend>
              {Object.entries(SCOPE_LABELS).map(([s, label]) => (
                <label key={s} className="flex items-center gap-2 text-sm text-slate-800">
                  <input type="checkbox" checked={scopes.includes(s)} onChange={() => toggle(s)} />
                  {label} <code className="text-[11px] text-slate-500">{s}</code>
                </label>
              ))}
            </fieldset>
            <button type="submit" disabled={busy || !name.trim() || !scopes.length}
              className="text-sm font-semibold px-4 py-2.5 rounded-xl bg-slate-900 text-white disabled:bg-slate-300">
              Create key
            </button>
          </form>

          {error && <p role="alert" className="text-sm rounded-lg px-3 py-2 bg-rose-50 border border-rose-200 text-rose-900">{error}</p>}

          <section aria-labelledby="keys-h" className="space-y-2">
            <h3 id="keys-h" className="text-sm font-semibold text-slate-900">Keys</h3>
            {keys === null ? <p className="text-sm text-slate-500">Loading…</p> : keys.length === 0 ? (
              <p className="text-sm text-slate-600">No keys yet.</p>
            ) : (
              <ul className="divide-y divide-slate-100 border border-slate-200 rounded-xl">
                {keys.map((k) => (
                  <li key={k.id} className="px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                    <span className="min-w-0">
                      <span className="text-sm font-semibold text-slate-900">{k.name}</span>
                      <code className="ml-2 text-xs text-slate-500">{k.prefix}…</code>
                      {k.status !== 'active' && (
                        <span className="ml-2 text-[11px] font-semibold px-2 py-0.5 rounded-full bg-slate-100 text-slate-600">{k.status}</span>
                      )}
                      <span className="block text-xs text-slate-500">
                        {k.scopes.join(', ')} · created {when(k.created_at)}{k.created_by ? ` by ${k.created_by}` : ''}
                        {k.expires_at && k.status === 'active' ? ` · expires ${when(k.expires_at)}` : ''}
                        {` · ${k.last_used_at ? `last used ${when(k.last_used_at)}` : 'never used'}`}
                      </span>
                    </span>
                    {k.status === 'active' && (confirming === k.id ? (
                      <span className="flex items-center gap-2 text-xs">
                        <span className="text-slate-700">Revoke? Anything using it stops at once.</span>
                        <button type="button" disabled={busy} onClick={() => revoke(k.id)}
                          className="font-semibold px-2.5 py-1.5 rounded-lg bg-rose-600 text-white hover:bg-rose-700">Revoke</button>
                        <button type="button" onClick={() => setConfirming(null)} className="font-semibold text-slate-600 hover:text-slate-900">Keep</button>
                      </span>
                    ) : (
                      <button type="button" onClick={() => setConfirming(k.id)}
                        className="text-xs font-semibold text-slate-500 hover:text-rose-700">Revoke…</button>
                    ))}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
