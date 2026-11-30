import React, { useCallback, useEffect, useState } from 'react';
import { API_ENDPOINTS, apiFetch } from '../../config/api';
import useDialog from './useDialog';
import ConnectorLogo from './ConnectorLogo';
import ConnectorStatusBadge, { Spinner } from './ConnectorStatusBadge';
import ActivityList from '../workflows/ActivityList';
import {
  AUTH,
  CAP,
  STATES,
  connectionState,
  connectionSubtitle,
  formatAbsolute,
  formatWhen,
  hasCap,
} from './connectorState';

/** Format a capability id like "slack.post_message" → "Post message" */
function capabilityLabel(cap) {
  if (!cap) return '';
  const last = cap.includes('.') ? cap.split('.').pop() : cap;
  return last.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
}

const FREQUENCIES = [
  ['hourly', 'Every hour'],
  ['daily', 'Every day'],
  ['weekly', 'Every week'],
];

/**
 * Sub-hourly rates. Two separate things have to be true to offer them.
 *
 * The source has to afford it. Every sync re-reads the whole table and
 * replaces it -- there is no cursor -- so a 5-minute schedule against
 * QuickBooks, Xero or NetSuite means 288 full copies a day of a ledger that
 * changes a few times a day. Intuit's documented limit is 500 requests a
 * minute per company, which a small table will not reach; the real risk is a
 * large paging table, and five failures in a row auto-pause the schedule, so
 * the visible result is sync quietly stopping.
 *
 * The host has to keep it. The scheduler runs inside the API process, and the
 * hosted free tier sleeps after ~15 minutes idle, so there a sub-hourly pull
 * is not late -- it does not happen until someone next opens the app.
 * `subHourlyEnabled` comes from /api/me's capabilities, which reports the
 * deployment's own SUB_HOURLY_SYNC_ENABLED.
 *
 * The backend refuses both cases for the same reasons (sub_hourly_refusal in
 * app/tasks/pull.py). This just does not dangle an option that would be
 * refused, or worse, accepted and then skipped.
 */
const SUB_HOURLY = [
  ['5min', 'Every 5 minutes'],
  ['15min', 'Every 15 minutes'],
];
const SQL_KINDS = new Set(['postgres', 'postgresql', 'mysql', 'sqlite']);

export function frequencyOptions(sourceKind, subHourlyEnabled = false) {
  const sourceAffordsIt = SQL_KINDS.has(String(sourceKind || '').toLowerCase());
  return sourceAffordsIt && subHourlyEnabled ? [...SUB_HOURLY, ...FREQUENCIES] : FREQUENCIES;
}

/**
 * True when this source could have had sub-hourly sync and only the host is
 * stopping it -- the one case worth explaining, because the reader would
 * otherwise wonder why a direct SQL source cannot sync faster than hourly.
 * A QuickBooks source is not told about an option it was never eligible for.
 */
export function subHourlyBlockedByHost(sourceKind, subHourlyEnabled = false) {
  return SQL_KINDS.has(String(sourceKind || '').toLowerCase()) && !subHourlyEnabled;
}

const Section = ({ title, children, aside }) => (
  <section className="bg-white border border-slate-200 rounded-2xl p-4 sm:p-5 space-y-3">
    <div className="flex items-center justify-between gap-2">
      <h4 className="text-xs font-bold uppercase tracking-wider text-slate-400">{title}</h4>
      {aside}
    </div>
    {children}
  </section>
);

const Row = ({ label, children }) => (
  <div className="flex items-start justify-between gap-4 py-1.5 text-xs border-t border-slate-100 first:border-t-0">
    <dt className="text-slate-500 shrink-0">{label}</dt>
    <dd className="text-slate-800 font-medium text-right break-all">{children}</dd>
  </div>
);

const btn = {
  primary: 'px-3 py-1.5 text-xs font-semibold bg-blue-600 hover:bg-blue-700 text-white rounded-lg disabled:opacity-50 inline-flex items-center gap-1.5',
  secondary: 'px-3 py-1.5 text-xs font-semibold bg-slate-100 hover:bg-slate-200 text-slate-700 border border-slate-200 rounded-lg disabled:opacity-50 inline-flex items-center gap-1.5',
  warn: 'px-3 py-1.5 text-xs font-semibold bg-amber-500 hover:bg-amber-600 text-white rounded-lg disabled:opacity-50 inline-flex items-center gap-1.5',
};

/**
 * Slide-over with everything about one saved connection: health, settings,
 * the tables it exposes, its sync schedule, granted access, and disconnect.
 * Mutations go through the existing /api/sources endpoints; the hub
 * refreshes its catalog afterwards via onChanged.
 */
export default function ConnectionDetailsPanel({
  connection,
  spec,
  viewer,
  busy,
  onClose,
  onTest,
  onReauth,
  onEdit,
  onDisconnect,
  onChanged,
  notify,
  // Whether this deployment keeps a sub-hourly promise. Defaults to false so
  // a caller that does not pass it cannot accidentally offer 5-minute sync.
  subHourlySync = false,
}) {
  const ref = useDialog(true, onClose);
  const state = connectionState(connection, busy);
  const stateInfo = STATES[state];
  const isBuiltIn = connection.built_in;
  const canTables = hasCap(spec, CAP.TABLES);
  const canSchedule = hasCap(spec, CAP.SCHEDULE);
  const canWrite = hasCap(spec, CAP.WRITE);
  const healthy = connection.status === 'connected';
  const isAction = spec?.role === 'action';

  // ---- recent activity for this connection --------------------------------
  const [events, setEvents] = useState(null);
  useEffect(() => {
    let live = true;
    apiFetch(`${API_ENDPOINTS.activity}?data_source_id=${connection.id}&limit=8`)
      .then((res) => live && setEvents(res.events))
      .catch(() => live && setEvents([]));
    return () => { live = false; };
  }, [connection.id, connection.status, connection.last_tested_at]);

  // ---- Slack test message --------------------------------------------------
  const [testMsgBusy, setTestMsgBusy] = useState(false);
  const sendTestMessage = async () => {
    setTestMsgBusy(true);
    try {
      const res = await apiFetch(API_ENDPOINTS.slackTestMessage(connection.id), { method: 'POST' });
      if (res.success) onChanged(res.message);
      else {
        notify("The test message didn't go through.", 'error', res.message);
        onChanged();
      }
    } catch (e) {
      notify(e.message, 'error');
    } finally {
      setTestMsgBusy(false);
    }
  };

  // ---- rename ------------------------------------------------------------
  const [renaming, setRenaming] = useState(false);
  const [nameDraft, setNameDraft] = useState(connection.name);
  const [nameBusy, setNameBusy] = useState(false);
  const [nameError, setNameError] = useState(null);

  const saveName = async (e) => {
    e.preventDefault();
    const name = nameDraft.trim();
    if (!name) return setNameError('Name cannot be empty.');
    if (name.length > 100) return setNameError('Keep the name under 100 characters.');
    if (name === connection.name) return setRenaming(false);
    setNameBusy(true);
    try {
      await apiFetch(API_ENDPOINTS.sourceById(connection.id), { method: 'PATCH', body: { name } });
      setRenaming(false);
      setNameError(null);
      onChanged(`Renamed to '${name}'.`);
    } catch (err) {
      setNameError(err.message);
    } finally {
      setNameBusy(false);
    }
  };

  // ---- tables ------------------------------------------------------------
  const [tables, setTables] = useState(null);
  const [tablesError, setTablesError] = useState(null);
  const [tablesLoading, setTablesLoading] = useState(false);
  const [registering, setRegistering] = useState(null);

  const loadTables = useCallback(async () => {
    setTablesLoading(true);
    setTablesError(null);
    try {
      setTables((await apiFetch(API_ENDPOINTS.sourceTables(connection.id))) || []);
    } catch (e) {
      setTablesError(e.message);
    } finally {
      setTablesLoading(false);
    }
  }, [connection.id]);

  useEffect(() => {
    if ((canTables || canSchedule) && healthy) loadTables();
  }, [canTables, canSchedule, healthy, loadTables]);

  const registerTable = async (t) => {
    setRegistering(t.name);
    try {
      const ds = await apiFetch(API_ENDPOINTS.datasets, {
        method: 'POST',
        body: { data_source_id: connection.id, physical_name: t.name },
      });
      setTables((cur) => (cur || []).map((x) => (x.name === t.name ? { ...x, registered: true } : x)));
      onChanged(`'${ds.display_name}' is now a dataset you can ask about in Finance Chat.`);
    } catch (e) {
      notify(e.message, 'error');
    } finally {
      setRegistering(null);
    }
  };

  // ---- schedule ----------------------------------------------------------
  const schedule = connection.schedule;
  const [schedDraft, setSchedDraft] = useState(() => ({
    table_name: schedule?.table_name || '',
    frequency: schedule?.frequency || 'daily',
    is_active: schedule ? schedule.is_active : true,
  }));
  const [schedBusy, setSchedBusy] = useState(null); // 'save' | 'sync'

  const saveSchedule = async (e) => {
    e.preventDefault();
    if (!schedDraft.table_name) return notify('Pick a table to sync.', 'error');
    setSchedBusy('save');
    try {
      await apiFetch(API_ENDPOINTS.sourceSchedule(connection.id), { method: 'POST', body: schedDraft });
      onChanged(schedDraft.is_active ? 'Sync schedule saved.' : 'Sync schedule saved and paused.');
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setSchedBusy(null);
    }
  };

  const syncNow = async () => {
    setSchedBusy('sync');
    try {
      const res = await apiFetch(API_ENDPOINTS.sourceSync(connection.id), { method: 'POST' });
      if (res.last_status === 'success') onChanged(`Synced '${res.table_name}'.`);
      else {
        notify(`Sync failed: ${res.last_error || 'unknown error'}`, 'error');
        onChanged();
      }
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setSchedBusy(null);
    }
  };

  // ---- write access ------------------------------------------------------
  const [writeBusy, setWriteBusy] = useState(false);
  const toggleWrite = async () => {
    setWriteBusy(true);
    try {
      await apiFetch(API_ENDPOINTS.sourceWriteEnable(connection.id), {
        method: 'POST',
        body: { enabled: !connection.write_enabled },
      });
      onChanged(connection.write_enabled ? 'Write access revoked.' : 'Write access granted.');
    } catch (err) {
      notify(err.message, 'error');
    } finally {
      setWriteBusy(false);
    }
  };

  const details = () => {
    switch (connection.connector_id) {
      case 'postgres':
      case 'mysql':
        return (
          <>
            <Row label="Host">{connection.host || '—'}{connection.port ? `:${connection.port}` : ''}</Row>
            <Row label="Database">{connection.database || '—'}</Row>
            <Row label="Schema">{connection.schema || 'Default'}</Row>
            <Row label="Username">{connection.username || '—'}</Row>
            <Row label="Password">{connection.has_credentials ? 'Stored, encrypted' : 'None'}</Row>
          </>
        );
      case 'xero':
        return (
          <>
            <Row label="Organisation">{connection.tenant_name || '—'}</Row>
            <Row label="Currency">{connection.currency || '—'}</Row>
            <Row label="Access tokens">{connection.has_credentials ? 'Stored, encrypted' : 'Missing'}</Row>
          </>
        );
      case 'quickbooks':
        return (
          <>
            <Row label="Company ID">{connection.realm_id || '—'}</Row>
            <Row label="Environment">{connection.environment || 'sandbox'}</Row>
            <Row label="Access tokens">{connection.has_credentials ? 'Stored, encrypted' : 'Missing'}</Row>
          </>
        );
      case 'file':
        return <Row label="File">{connection.original_filename || '—'}</Row>;
      case 'slack':
        return (
          <>
            <Row label="Webhook"><span className="font-mono">{connection.webhook_hint || '—'}</span></Row>
            <Row label="Delivery">{connection.verified_at ? `Verified ${formatAbsolute(connection.verified_at)}` : 'Not verified yet'}</Row>
            <Row label="Credential">Stored, encrypted</Row>
          </>
        );
      default:
        return null;
    }
  };

  const reauthAvailable = spec && [AUTH.CREDENTIALS, AUTH.OAUTH2, AUTH.WEBHOOK].includes(spec.auth_type) && spec.available;

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="absolute inset-0 bg-slate-900/40 backdrop-blur-xs" onClick={onClose} aria-hidden="true" />
      <aside
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby="conn-details-title"
        className="relative w-full sm:max-w-xl h-full bg-slate-50 shadow-2xl flex flex-col"
      >
        {/* Header */}
        <div className="bg-white border-b border-slate-200 px-4 sm:px-6 py-4 flex items-start gap-3 shrink-0">
          <div className="w-11 h-11 rounded-xl bg-slate-50 border border-slate-200 flex items-center justify-center shrink-0">
            <ConnectorLogo connectorId={connection.connector_id} size={26} />
          </div>
          <div className="flex-1 min-w-0">
            {renaming ? (
              <form onSubmit={saveName} className="flex items-center gap-2">
                <label htmlFor="conn-rename" className="sr-only">Connection name</label>
                <input
                  id="conn-rename"
                  value={nameDraft}
                  maxLength={100}
                  onChange={(e) => { setNameDraft(e.target.value); setNameError(null); }}
                  className="flex-1 min-w-0 border border-slate-200 rounded-lg px-2 py-1 text-sm font-semibold focus:outline-none focus:ring-2 focus:ring-blue-500"
                  aria-invalid={!!nameError}
                  autoFocus
                />
                <button type="submit" disabled={nameBusy} className={btn.primary}>{nameBusy ? 'Saving…' : 'Save'}</button>
                <button type="button" onClick={() => { setRenaming(false); setNameDraft(connection.name); setNameError(null); }} className={btn.secondary}>Cancel</button>
              </form>
            ) : (
              <div className="flex items-center gap-2 min-w-0">
                <h3 id="conn-details-title" className="font-bold text-slate-900 truncate">{connection.name}</h3>
                {!isBuiltIn && (
                  <button
                    type="button"
                    onClick={() => setRenaming(true)}
                    className="p-1 text-slate-400 hover:text-slate-700 rounded"
                    aria-label="Rename connection"
                    title="Rename"
                  >
                    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 20h9" /><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z" /></svg>
                  </button>
                )}
              </div>
            )}
            {nameError && <p role="alert" className="text-[11px] text-rose-600 mt-1">{nameError}</p>}
            <p className="text-[11px] text-slate-500 font-mono truncate mt-0.5">{connectionSubtitle(connection)}</p>
            <div className="mt-1.5"><ConnectorStatusBadge state={state} /></div>
          </div>
          <button type="button" onClick={onClose} aria-label="Close details" className="p-1.5 -mr-1.5 text-slate-400 hover:text-slate-700 hover:bg-slate-100 rounded-lg">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></svg>
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-4">
          {/* Health */}
          <Section title="Connection health">
            {!healthy && (
              <div className={`rounded-xl border p-3 text-xs ${connection.status === 'auth_required' ? 'bg-amber-50 border-amber-200 text-amber-900' : connection.status === 'error' ? 'bg-rose-50 border-rose-200 text-rose-800' : 'bg-slate-50 border-slate-200 text-slate-700'}`}>
                {stateInfo.hint && <p className="font-semibold">{stateInfo.hint}</p>}
                {connection.status_detail && <p className="mt-1 break-words opacity-90">{connection.status_detail}</p>}
              </div>
            )}
            <dl>
              <Row label="Last checked">
                <span title={formatAbsolute(connection.last_tested_at)}>{isBuiltIn ? 'Always available' : formatWhen(connection.last_tested_at)}</span>
              </Row>
              {!isAction && <Row label="Datasets">{connection.dataset_count}</Row>}
              {connection.created_at && <Row label="Connected">{formatAbsolute(connection.created_at)}</Row>}
            </dl>
            {!isBuiltIn && (
              <div className="flex flex-wrap gap-2 pt-1">
                {connection.status === 'auth_required' && reauthAvailable && (
                  <button type="button" onClick={() => onReauth(connection)} className={btn.warn}>
                    {spec?.auth_type === AUTH.WEBHOOK ? 'Replace webhook' : 'Re-authenticate'}
                  </button>
                )}
                {hasCap(spec, CAP.NOTIFY) && (
                  <button type="button" onClick={sendTestMessage} disabled={testMsgBusy} className={btn.secondary}>
                    {testMsgBusy && <Spinner />}
                    {testMsgBusy ? 'Sending…' : 'Send test message'}
                  </button>
                )}
                {spec?.auth_type === AUTH.WEBHOOK && connection.status !== 'auth_required' && (
                  <button type="button" onClick={() => onReauth(connection)} className={btn.secondary}>Replace webhook</button>
                )}
                {hasCap(spec, CAP.TEST) && (
                  <button type="button" onClick={() => onTest(connection)} disabled={!!busy[connection.id]} className={btn.secondary}>
                    {busy[connection.id] === 'test' && <Spinner />}
                    {busy[connection.id] === 'test' ? 'Testing…' : healthy ? 'Test connection' : 'Retry'}
                  </button>
                )}
                {hasCap(spec, CAP.EDIT) && (
                  <button type="button" onClick={() => onEdit(connection)} className={btn.secondary}>Edit settings</button>
                )}
                {connection.status !== 'auth_required' && spec?.auth_type === AUTH.OAUTH2 && reauthAvailable && (
                  <button type="button" onClick={() => onReauth(connection)} className={btn.secondary}>Reconnect</button>
                )}
              </div>
            )}
          </Section>

          {/* Details */}
          {details() && (
            <Section title="Details"><dl>{details()}</dl></Section>
          )}

          {/* What this connection lets Sidwell do */}
          {(spec?.provides || []).length > 0 && (
            <Section title="Capabilities in workflows">
              <ul className="flex flex-wrap gap-1.5">
                {spec.provides.map((c) => (
                  <li key={c} className="px-2 py-1 rounded-lg bg-indigo-50 border border-indigo-100 text-[11px] font-medium text-indigo-800">
                    {capabilityLabel(c)}
                  </li>
                ))}
              </ul>
              <p className="text-[11px] text-slate-500">
                {isAction
                  ? 'Anything sent through this connection by a workflow waits for approval unless an owner changes that policy.'
                  : 'Workflows read through this connection with the same read-only access shown below. Writing results back always needs an owner\u2019s approval.'}
              </p>
            </Section>
          )}

          {/* Tables */}
          {canTables && (
            <Section
              title="Available tables"
              aside={healthy && (
                <button type="button" onClick={loadTables} disabled={tablesLoading} className="text-[11px] font-semibold text-blue-600 hover:text-blue-700 disabled:opacity-50">
                  {tablesLoading ? 'Loading…' : 'Refresh'}
                </button>
              )}
            >
              {!healthy ? (
                <p className="text-xs text-slate-500">Fix the connection to browse its tables.</p>
              ) : tablesLoading && !tables ? (
                <div className="space-y-2">{[0, 1, 2].map((i) => <div key={i} className="h-8 rounded-lg bg-slate-100 animate-pulse" />)}</div>
              ) : tablesError ? (
                <div role="alert" className="text-xs text-rose-700 space-y-1.5">
                  <p>{tablesError}</p>
                  <button type="button" onClick={loadTables} className="font-semibold underline">Try again</button>
                </div>
              ) : tables && tables.length === 0 ? (
                <p className="text-xs text-slate-500">No tables or views are visible to this user{connection.schema ? ` in schema '${connection.schema}'` : ''}.</p>
              ) : (
                <ul className="divide-y divide-slate-100 -my-1">
                  {(tables || []).map((t) => (
                    <li key={t.name} className="flex items-center justify-between gap-3 py-2">
                      <div className="min-w-0">
                        <p className="text-xs font-mono text-slate-800 truncate">{t.name}</p>
                        <p className="text-[10px] text-slate-400">{t.kind}</p>
                      </div>
                      {t.registered ? (
                        <span className="text-[10px] font-bold text-emerald-700 bg-emerald-50 border border-emerald-200 px-2 py-0.5 rounded-full shrink-0">Dataset</span>
                      ) : (
                        <button type="button" onClick={() => registerTable(t)} disabled={!!registering} className={`${btn.secondary} shrink-0`}>
                          {registering === t.name && <Spinner />}
                          {registering === t.name ? 'Adding…' : 'Add as dataset'}
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </Section>
          )}

          {/* Sync */}
          {canSchedule && (
            <Section title="Scheduled sync">
              <p className="text-xs text-slate-500">
                Copy one table into Sidwell on a schedule so questions about it don&rsquo;t hit the source each time. Read-only.
              </p>
              {schedule && (
                <dl className="rounded-xl bg-slate-50 border border-slate-200 px-3 py-1">
                  <Row label="Status">
                    {schedule.is_active ? 'Active' : schedule.consecutive_failures >= 5 ? 'Paused after repeated failures' : 'Paused'}
                  </Row>
                  <Row label="Last run">
                    <span title={formatAbsolute(schedule.last_run)}>
                      {formatWhen(schedule.last_run)}
                      {schedule.last_status && ` · ${schedule.last_status === 'success' ? 'succeeded' : 'failed'}`}
                    </span>
                  </Row>
                  {schedule.is_active && <Row label="Next run"><span title={formatAbsolute(schedule.next_run)}>{formatWhen(schedule.next_run)}</span></Row>}
                  {schedule.last_status === 'error' && schedule.last_error && (
                    <Row label="Last error"><span className="text-rose-700 font-normal">{schedule.last_error}</span></Row>
                  )}
                </dl>
              )}
              <form onSubmit={saveSchedule} className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label htmlFor="sched-table" className="block text-xs font-semibold text-slate-600 mb-1">Table</label>
                  <select
                    id="sched-table"
                    value={schedDraft.table_name}
                    onChange={(e) => setSchedDraft((d) => ({ ...d, table_name: e.target.value }))}
                    disabled={!healthy || !tables}
                    className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-xs bg-white disabled:bg-slate-50"
                  >
                    <option value="">{healthy ? (tables ? 'Select a table…' : 'Loading tables…') : 'Unavailable'}</option>
                    {schedDraft.table_name && !(tables || []).some((t) => t.name === schedDraft.table_name) && (
                      <option value={schedDraft.table_name}>{schedDraft.table_name}</option>
                    )}
                    {(tables || []).map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
                  </select>
                </div>
                <div>
                  <label htmlFor="sched-freq" className="block text-xs font-semibold text-slate-600 mb-1">Frequency</label>
                  <select
                    id="sched-freq"
                    value={schedDraft.frequency}
                    onChange={(e) => setSchedDraft((d) => ({ ...d, frequency: e.target.value }))}
                    className="w-full border border-slate-200 rounded-lg px-2 py-1.5 text-xs bg-white"
                  >
                    {frequencyOptions(connection?.kind, subHourlySync).map(([v, l]) => (
                      <option key={v} value={v}>{l}</option>
                    ))}
                  </select>
                  {subHourlyBlockedByHost(connection?.kind, subHourlySync) && (
                    <p className="mt-1 text-[11px] leading-snug text-slate-500">
                      Faster than hourly isn&apos;t available on this server: it sleeps when
                      nobody is using it, so a shorter schedule would be skipped rather
                      than run early.
                    </p>
                  )}
                </div>
                <label className="sm:col-span-2 flex items-center gap-2 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={schedDraft.is_active}
                    onChange={(e) => setSchedDraft((d) => ({ ...d, is_active: e.target.checked }))}
                    className="rounded border-slate-300 text-blue-600 focus:ring-blue-500"
                  />
                  Run on schedule
                </label>
                <div className="sm:col-span-2 flex flex-wrap gap-2">
                  <button type="submit" disabled={!!schedBusy || !schedDraft.table_name} className={btn.primary}>
                    {schedBusy === 'save' && <Spinner />}
                    {schedule ? 'Update schedule' : 'Save schedule'}
                  </button>
                  {schedule && (
                    <button type="button" onClick={syncNow} disabled={!!schedBusy || !healthy} className={btn.secondary}>
                      {schedBusy === 'sync' && <Spinner />}
                      {schedBusy === 'sync' ? 'Syncing…' : 'Sync now'}
                    </button>
                  )}
                </div>
              </form>
            </Section>
          )}

          {/* Permissions */}
          {spec && spec.permissions.length > 0 && (
            <Section title="Access granted">
              <ul className="space-y-1.5">
                {spec.permissions.map((p) => (
                  <li key={p} className="flex items-start gap-2 text-xs text-slate-700">
                    <svg className="w-3.5 h-3.5 mt-0.5 text-emerald-600 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12" /></svg>
                    <span>{p}</span>
                  </li>
                ))}
              </ul>
              {canWrite && (
                <div className="flex items-start justify-between gap-4 pt-3 border-t border-slate-100">
                  <div>
                    <p className="text-xs font-semibold text-slate-800" id="write-access-label">Write access</p>
                    <p className="text-[11px] text-slate-500 mt-0.5">
                      Lets Sidwell write rows back into this database (for example, posting journal entries). Every write is audit-logged.
                      {!viewer?.can_manage_permissions && ' Only the workspace owner can change this.'}
                    </p>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={!!connection.write_enabled}
                    aria-labelledby="write-access-label"
                    onClick={toggleWrite}
                    disabled={writeBusy || !viewer?.can_manage_permissions}
                    className={`relative inline-flex h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-1 ${connection.write_enabled ? 'bg-blue-600' : 'bg-slate-300'}`}
                  >
                    <span className={`absolute top-0.5 left-0.5 h-4 w-4 rounded-full bg-white shadow transition-transform ${connection.write_enabled ? 'translate-x-4' : ''}`} />
                  </button>
                </div>
              )}
            </Section>
          )}

          {/* History: syncs, tests, auth problems, workflow reads */}
          <Section title="Recent activity">
            <ActivityList events={events} compact emptyText="Nothing recorded for this connection yet." />
          </Section>

          {/* Disconnect */}
          {!isBuiltIn && (
            <Section title="Disconnect">
              <p className="text-xs text-slate-500">
                Removes this connection{connection.dataset_count ? ` and its ${connection.dataset_count} dataset${connection.dataset_count === 1 ? '' : 's'}` : ''} from Sidwell
                {spec?.auth_type === AUTH.OAUTH2 ? ' and revokes Sidwell’s access at the provider' : ''}.
              </p>
              <button
                type="button"
                onClick={() => onDisconnect(connection)}
                disabled={!!busy[connection.id]}
                className="px-3 py-1.5 text-xs font-semibold bg-rose-50 hover:bg-rose-100 border border-rose-200 text-rose-700 rounded-lg disabled:opacity-50"
              >
                Disconnect
              </button>
            </Section>
          )}
        </div>
      </aside>
    </div>
  );
}
