import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { API_ENDPOINTS, apiFetch } from '../../config/api';
import { CatalogCard, ConnectionCard } from './ConnectorCards';
import ConnectFlowModal from './ConnectFlowModal';
import ConnectionDetailsPanel from './ConnectionDetailsPanel';
import ConfirmDialog from './ConfirmDialog';
import {
  AUTH,
  NEEDS_ATTENTION,
  connectionState,
  connectionSubtitle,
  describeOAuthError,
} from './connectorState';

const STATUS_FILTERS = [
  ['all', 'All'],
  ['connected', 'Connected'],
  ['attention', 'Needs attention'],
  ['not_connected', 'Not connected'],
];

const PlugIcon = ({ size = 22 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 22v-5" />
    <path d="M9 8V2" />
    <path d="M15 8V2" />
    <path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z" />
  </svg>
);

function Notice({ notice, onDismiss }) {
  if (!notice) return null;
  const isError = notice.type === 'error';
  return (
    <div
      role={isError ? 'alert' : 'status'}
      className={`flex items-start gap-3 rounded-xl border px-4 py-3 text-xs ${isError ? 'bg-rose-50 border-rose-200 text-rose-800' : 'bg-emerald-50 border-emerald-200 text-emerald-800'}`}
    >
      <span aria-hidden="true" className="font-bold">{isError ? '!' : '✓'}</span>
      <div className="flex-1 min-w-0 space-y-1">
        <p className="font-semibold break-words">{notice.text}</p>
        {notice.detail && <p className="opacity-90 break-words">{notice.detail}</p>}
      </div>
      <button type="button" onClick={onDismiss} aria-label="Dismiss message" className="opacity-60 hover:opacity-100 shrink-0">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></svg>
      </button>
    </div>
  );
}

const SkeletonGrid = ({ n = 3 }) => (
  <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-4" aria-hidden="true">
    {Array.from({ length: n }).map((_, i) => (
      <div key={i} className="bg-white border border-slate-200 rounded-2xl p-5 h-40 animate-pulse">
        <div className="w-10 h-10 rounded-xl bg-slate-100" />
        <div className="h-3 w-32 bg-slate-100 rounded mt-4" />
        <div className="h-3 w-48 bg-slate-100 rounded mt-2" />
      </div>
    ))}
  </div>
);

/**
 * The Connectors tab: discover, connect, manage and disconnect data sources.
 * Renders from GET /api/connectors (catalog + this org's connections); every
 * state shown comes from the backend except the transient "connecting" and
 * "disconnected" states for actions taken in this session.
 */
export default function ConnectorsHub({
  user,
  authReady = true,
  onRequestSignIn,
  onDataChanged,
  oauthResult,
  onOAuthResultHandled,
  onOpenClose,
  // Inside the Data Sources page, which has its own header: skip this one.
  embedded = false,
}) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(null);

  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');

  const [busy, setBusy] = useState({}); // connection id -> 'test' | 'disconnect'
  const [flow, setFlow] = useState(null); // { spec, mode, connection, key }
  const [connectingSpecId, setConnectingSpecId] = useState(null);
  const [recentlyDisconnected, setRecentlyDisconnected] = useState(() => new Set());
  const [detailsId, setDetailsId] = useState(null);
  const [confirm, setConfirm] = useState(null);
  const [notice, setNotice] = useState(null);
  const noticeTimer = useRef(null);

  const notify = useCallback((text, type = 'success', detail) => {
    clearTimeout(noticeTimer.current);
    setNotice({ text, type, detail });
    // Successes fade on their own; errors stay until dismissed.
    if (type !== 'error') noticeTimer.current = setTimeout(() => setNotice(null), 6000);
  }, []);
  useEffect(() => () => clearTimeout(noticeTimer.current), []);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      setData(await apiFetch(API_ENDPOINTS.connectors));
    } catch (e) {
      if (e.status === 401) {
        setLoadError('Your session has expired. Sign in again to manage connectors.');
      } else {
        setLoadError(e.isNetworkError ? e.message : `Couldn't load connectors: ${e.message}`);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // Only once Firebase has reported, and only for a signed-in user. Calling
    // the API anonymously returns 401 (AUTH_OPTIONAL=false) and rendered "Your
    // session has expired" at someone who never had a session.
    if (!authReady || !user) return;
    load();
  }, [load, authReady, user]);

  const afterChange = useCallback(async () => {
    await load();
    if (onDataChanged) onDataChanged();
  }, [load, onDataChanged]);

  // ---- derived -------------------------------------------------------------
  const specs = useMemo(() => (data ? data.connectors : []), [data]);
  const specById = useMemo(() => Object.fromEntries(specs.map((s) => [s.id, s])), [specs]);
  const categoryLabel = useMemo(
    () => Object.fromEntries((data?.categories || []).map((c) => [c.id, c.label])),
    [data]
  );
  const connections = useMemo(
    () => specs.flatMap((s) => s.connections.map((c) => ({ ...c, connector_id: c.connector_id || s.id }))),
    [specs]
  );
  const detailsConnection = connections.find((c) => c.id === detailsId) || null;

  const counts = useMemo(() => {
    const states = connections.map((c) => connectionState(c));
    return {
      connected: states.filter((s) => s === 'connected').length,
      attention: states.filter((s) => NEEDS_ATTENTION.has(s)).length,
      available: specs.filter((s) => s.status === 'available' && s.auth_type !== AUTH.BUILT_IN && s.available).length,
    };
  }, [connections, specs]);

  const q = search.trim().toLowerCase();
  const matches = (...parts) => !q || parts.some((p) => (p || '').toLowerCase().includes(q));
  const inCategory = (spec) => category === 'all' || spec?.category === category;

  const visibleConnections = connections
    .filter((c) => {
      const spec = specById[c.connector_id];
      if (!inCategory(spec)) return false;
      if (!matches(c.name, connectionSubtitle(c), spec?.name)) return false;
      const st = connectionState(c, busy);
      if (statusFilter === 'connected') return st === 'connected';
      if (statusFilter === 'attention') return NEEDS_ATTENTION.has(st);
      return statusFilter !== 'not_connected';
    })
    // Problems first, then most recent.
    .sort((a, b) => Number(NEEDS_ATTENTION.has(b.status)) - Number(NEEDS_ATTENTION.has(a.status)) || b.id - a.id);

  const catalogFilter = (s) =>
    inCategory(s) &&
    matches(s.name, s.description, categoryLabel[s.category]) &&
    (statusFilter === 'all' || (statusFilter === 'not_connected' && s.connections.length === 0));

  const visibleAvailable = specs.filter((s) => s.status === 'available' && s.auth_type !== AUTH.BUILT_IN && catalogFilter(s));
  const visiblePlanned = specs.filter((s) => s.status === 'planned' && catalogFilter(s));
  const nothingVisible = data && !visibleConnections.length && !visibleAvailable.length && !visiblePlanned.length;

  // ---- OAuth return ----------------------------------------------------------
  useEffect(() => {
    if (!oauthResult || !data) return;
    if (oauthResult.error) {
      notify(describeOAuthError(oauthResult.error), 'error');
    } else if (oauthResult.connectedId) {
      const conn = connections.find((c) => String(c.id) === String(oauthResult.connectedId));
      if (conn && conn.status !== 'connected') {
        notify(`${conn.name} authorized, but Sidwell couldn't read it yet.`, 'error', conn.status_detail);
      } else {
        notify(conn ? `Connected '${conn.name}'.` : 'Connected.');
      }
      if (conn) setDetailsId(conn.id);
      if (onDataChanged) onDataChanged();
    }
    if (onOAuthResultHandled) onOAuthResultHandled();
  }, [oauthResult, data]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- actions ---------------------------------------------------------------
  const setBusyFor = (id, value) =>
    setBusy((cur) => {
      const next = { ...cur };
      if (value) next[id] = value;
      else delete next[id];
      return next;
    });

  const testConnection = async (conn) => {
    setBusyFor(conn.id, 'test');
    try {
      const res = await apiFetch(API_ENDPOINTS.sourceTest(conn.id), { method: 'POST' });
      if (res.success) notify(`'${conn.name}' is reachable${res.latency_ms != null ? ` (${res.latency_ms}ms)` : ''}.`);
      else notify(`'${conn.name}' still can't connect.`, 'error', res.message);
      await load();
    } catch (e) {
      notify(e.message, 'error');
    } finally {
      setBusyFor(conn.id, null);
    }
  };

  const openFlow = (spec, mode = 'connect', connection = null) => {
    if (!spec) return;
    if (spec.auth_type === AUTH.LEDGER) {
      if (onOpenClose) onOpenClose();
      return;
    }
    setFlow({ spec, mode, connection, key: Date.now() });
  };

  const onFlowComplete = async (result) => {
    const specId = flow?.spec.id;
    setFlow(null);
    setConnectingSpecId(null);
    if (specId) {
      setRecentlyDisconnected((cur) => {
        const next = new Set(cur);
        next.delete(specId);
        return next;
      });
    }
    notify(result.text, result.type);
    await afterChange();
    if (result.type === 'error' && result.connectionId) setDetailsId(result.connectionId);
  };

  const onFlowBusy = useCallback(
    (isBusy) => setConnectingSpecId((cur) => (isBusy ? flow?.spec.id || cur : null)),
    [flow]
  );

  const disconnect = async () => {
    const conn = confirm;
    if (!conn) return;
    setBusyFor(conn.id, 'disconnect');
    try {
      const res = await apiFetch(API_ENDPOINTS.sourceById(conn.id), { method: 'DELETE' });
      setConfirm(null);
      setDetailsId(null);
      const spec = specById[conn.connector_id];
      if (spec && spec.connections.length <= 1) {
        setRecentlyDisconnected((cur) => new Set(cur).add(spec.id));
      }
      notify(
        `Disconnected '${conn.name}'.`,
        'success',
        res && res.remote_access_revoked === false
          ? "Sidwell couldn't confirm the grant was revoked at the provider. You can also remove Sidwell from the provider's connected-apps settings."
          : undefined
      );
      await afterChange();
    } catch (e) {
      notify(`Couldn't disconnect '${conn.name}'.`, 'error', e.message);
    } finally {
      setBusyFor(conn.id, null);
    }
  };

  // ---- gates -------------------------------------------------------------------
  if (!authReady) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center h-full bg-slate-50 p-8">
        <div className="w-14 h-14 rounded-2xl bg-slate-200 animate-pulse mb-4" />
        <div className="h-4 w-48 rounded bg-slate-200 animate-pulse mb-2" />
        <div className="h-3 w-64 rounded bg-slate-200 animate-pulse" />
      </div>
    );
  }

  if (!user) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center h-full bg-slate-50 p-8 text-center">
        <div className="w-12 h-12 rounded-2xl bg-blue-50 border border-blue-200 text-blue-600 flex items-center justify-center mb-4">
          <PlugIcon />
        </div>
        <p className="text-sm font-semibold text-slate-800">Sign in to manage connectors</p>
        <p className="mt-1 max-w-sm text-xs leading-relaxed text-slate-500">
          Connections belong to your organisation, so Sidwell needs to know who
          you are before it can show or change them.
        </p>
        <button
          type="button"
          onClick={onRequestSignIn}
          className="mt-4 px-4 py-2 rounded-xl bg-blue-600 text-white text-sm font-semibold hover:bg-blue-700 transition-colors"
        >
          Sign in
        </button>
      </div>
    );
  }

  const chip = (active) =>
    `px-3 py-1.5 text-xs font-medium rounded-lg whitespace-nowrap transition-colors ${active ? 'bg-blue-600 text-white font-bold' : 'text-slate-600 hover:bg-slate-100'}`;

  return (
    <div className={embedded ? 'font-sans relative' : 'flex-1 flex flex-col h-full bg-slate-50 overflow-hidden font-sans relative'}>
      {/* Header (left padding on mobile clears the fixed menu button) */}
      {!embedded && (
      <div className="bg-white border-b border-slate-200 pl-16 pr-4 md:px-8 py-3.5 shrink-0">
        <div className="max-w-6xl mx-auto flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-10 h-10 rounded-xl bg-blue-50 border border-blue-200 text-blue-600 hidden sm:flex items-center justify-center shrink-0">
              <PlugIcon />
            </div>
            <div className="min-w-0">
              <h2 className="text-lg font-bold text-slate-900 tracking-tight">Connectors</h2>
              <p className="text-xs text-slate-500">
                Connect the systems your numbers live in. Sidwell reads in place, asks before it can write, and keeps every credential encrypted.
              </p>
            </div>
          </div>
          <button
            onClick={load}
            disabled={loading}
            className="self-start sm:self-auto px-3 py-1.5 text-xs font-semibold text-slate-700 bg-slate-100 hover:bg-slate-200 border border-slate-200 rounded-lg disabled:opacity-60 shrink-0"
          >
            {loading ? 'Refreshing…' : 'Refresh'}
          </button>
        </div>

        {data && (
          <div className="max-w-6xl mx-auto mt-3 flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-slate-500 border-t border-slate-100 pt-2.5">
            <span><strong className="text-slate-900">{counts.connected}</strong> connected</span>
            <span className={counts.attention ? 'text-amber-700' : ''}>
              <strong className={counts.attention ? 'text-amber-800' : 'text-slate-900'}>{counts.attention}</strong> need{counts.attention === 1 ? 's' : ''} attention
            </span>
            <span><strong className="text-slate-900">{counts.available}</strong> connector{counts.available === 1 ? '' : 's'} available</span>
          </div>
        )}
      </div>
      )}

      {/* Body */}
      <div className={embedded ? '' : 'flex-1 overflow-y-auto p-4 sm:p-8'}>
        <div className={embedded ? 'space-y-4' : 'max-w-6xl mx-auto space-y-6'}>
          {embedded && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              {data && (
          <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-[11px] text-slate-500">
            <span><strong className="text-slate-900">{counts.connected}</strong> connected</span>
            <span className={counts.attention ? 'text-amber-700' : ''}>
              <strong className={counts.attention ? 'text-amber-800' : 'text-slate-900'}>{counts.attention}</strong> need{counts.attention === 1 ? 's' : ''} attention
            </span>
            <span><strong className="text-slate-900">{counts.available}</strong> connector{counts.available === 1 ? '' : 's'} available</span>
          </div>
        )}
              <button onClick={load} disabled={loading} className="text-xs font-semibold text-slate-600 hover:text-slate-900 disabled:opacity-60">
                {loading ? 'Refreshing…' : 'Refresh'}
              </button>
            </div>
          )}
          <Notice notice={notice} onDismiss={() => setNotice(null)} />

          {/* Toolbar */}
          <div className="flex flex-col lg:flex-row lg:items-center gap-3">
            <div className="relative flex-1 lg:max-w-xs">
              <svg className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                <circle cx="11" cy="11" r="7" /><line x1="21" y1="21" x2="16.65" y2="16.65" />
              </svg>
              <label htmlFor="connector-search" className="sr-only">Search connectors</label>
              <input
                id="connector-search"
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search connectors"
                maxLength={100}
                className="w-full pl-8 pr-3 py-2 text-sm bg-white border border-slate-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
            </div>
            <div className="flex items-center gap-1 overflow-x-auto -mx-1 px-1" role="group" aria-label="Filter by category">
              <button type="button" aria-pressed={category === 'all'} onClick={() => setCategory('all')} className={chip(category === 'all')}>All</button>
              {(data?.categories || [])
                .filter((c) => specs.some((s) => s.category === c.id))
                .map((c) => (
                  <button key={c.id} type="button" aria-pressed={category === c.id} onClick={() => setCategory(c.id)} className={chip(category === c.id)}>
                    {c.label}
                  </button>
                ))}
            </div>
            <div className="lg:ml-auto flex items-center gap-2">
              <label htmlFor="connector-status" className="text-[11px] font-semibold text-slate-400 shrink-0">Status</label>
              <select
                id="connector-status"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="text-xs border border-slate-200 rounded-lg px-2 py-1.5 bg-white text-slate-700 focus:outline-none focus:ring-1 focus:ring-blue-500"
              >
                {STATUS_FILTERS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </div>
          </div>

          {/* Load states */}
          {loading && !data && <SkeletonGrid n={6} />}
          {loadError && !loading && (
            <div role="alert" className="bg-white border border-rose-200 rounded-2xl p-8 text-center">
              <p className="text-sm font-semibold text-slate-800">{loadError}</p>
              <button onClick={load} className="mt-3 px-3 py-1.5 text-xs font-semibold bg-slate-800 hover:bg-slate-900 text-white rounded-lg">
                Try again
              </button>
            </div>
          )}

          {nothingVisible && (
            <div className="bg-white border border-dashed border-slate-300 rounded-2xl p-10 text-center">
              <p className="text-sm font-semibold text-slate-700">{q ? `No connectors match “${search.trim()}”` : 'Nothing matches these filters'}</p>
              <button
                type="button"
                onClick={() => { setSearch(''); setCategory('all'); setStatusFilter('all'); }}
                className="mt-2 text-xs font-semibold text-blue-600 hover:text-blue-700"
              >
                Clear filters
              </button>
            </div>
          )}

          {/* Your connections */}
          {data && visibleConnections.length > 0 && (
            <section aria-labelledby="your-connections" className="space-y-3">
              <h3 id="your-connections" className="font-bold text-slate-900 text-sm">Your connections</h3>
              <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-4">
                {visibleConnections.map((c) => (
                  <ConnectionCard
                    key={c.id}
                    connection={c}
                    spec={specById[c.connector_id]}
                    busy={busy}
                    onOpen={(conn) => setDetailsId(conn.id)}
                    onTest={testConnection}
                    onReauth={(conn) => openFlow(specById[conn.connector_id], 'reauth', conn)}
                  />
                ))}
              </div>
              {statusFilter === 'all' && !q && connections.every((c) => c.built_in) && (
                <p className="text-xs text-slate-500">
                  Only the built-in sample data is connected. Add a connector below to work with your own numbers.
                </p>
              )}
            </section>
          )}

          {/* Available */}
          {data && visibleAvailable.length > 0 && (
            <section aria-labelledby="available-connectors" className="space-y-3">
              <h3 id="available-connectors" className="font-bold text-slate-900 text-sm">Available connectors</h3>
              <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-4">
                {visibleAvailable.map((s) => (
                  <CatalogCard
                    key={s.id}
                    spec={s}
                    connecting={connectingSpecId === s.id}
                    disconnected={recentlyDisconnected.has(s.id)}
                    onConnect={(spec) => openFlow(spec)}
                  />
                ))}
              </div>
            </section>
          )}

          {/* Planned */}
          {data && visiblePlanned.length > 0 && (
            <section aria-labelledby="planned-connectors" className="space-y-3">
              <div>
                <h3 id="planned-connectors" className="font-bold text-slate-900 text-sm">Planned</h3>
                <p className="text-xs text-slate-500">On the roadmap. These can&rsquo;t be connected yet.</p>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-4">
                {visiblePlanned.map((s) => (
                  <CatalogCard key={s.id} spec={s} onConnect={() => {}} />
                ))}
              </div>
            </section>
          )}
        </div>
      </div>

      {detailsConnection && (
        <ConnectionDetailsPanel
          key={detailsConnection.id}
          connection={detailsConnection}
          spec={specById[detailsConnection.connector_id]}
          viewer={data?.viewer}
          busy={busy}
          subHourlySync={Boolean(user?.capabilities?.sub_hourly_sync)}
          onClose={() => setDetailsId(null)}
          onTest={testConnection}
          onReauth={(conn) => openFlow(specById[conn.connector_id], 'reauth', conn)}
          onEdit={(conn) => openFlow(specById[conn.connector_id], 'edit', conn)}
          onDisconnect={(conn) => setConfirm(conn)}
          onChanged={async (msg) => {
            if (msg) notify(msg);
            await afterChange();
          }}
          notify={notify}
        />
      )}

      {flow && (
        <ConnectFlowModal
          key={flow.key}
          isOpen
          spec={flow.spec}
          mode={flow.mode}
          connection={flow.connection}
          onClose={() => { setFlow(null); setConnectingSpecId(null); }}
          onComplete={onFlowComplete}
          onBusyChange={onFlowBusy}
        />
      )}

      <ConfirmDialog
        isOpen={!!confirm}
        title={confirm ? `Disconnect ${confirm.name}?` : ''}
        confirmLabel="Disconnect"
        busy={!!(confirm && busy[confirm.id] === 'disconnect')}
        onClose={() => setConfirm(null)}
        onConfirm={disconnect}
        body={
          confirm && (
            <>
              <p>
                Sidwell will stop reading from this source
                {confirm.dataset_count
                  ? ` and remove its ${confirm.dataset_count} dataset${confirm.dataset_count === 1 ? '' : 's'}`
                  : ''}
                {confirm.schedule ? ', including its sync schedule' : ''}. Saved credentials are deleted.
              </p>
              {specById[confirm.connector_id]?.auth_type === AUTH.OAUTH2 && (
                <p>Sidwell&rsquo;s access will also be revoked at the provider.</p>
              )}
              <p className="text-slate-400">Past chat answers stay in your history.</p>
            </>
          )
        }
      />
    </div>
  );
}
