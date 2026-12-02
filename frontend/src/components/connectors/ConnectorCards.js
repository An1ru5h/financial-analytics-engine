import React from 'react';
import ConnectorLogo from './ConnectorLogo';
import ConnectorStatusBadge, { Spinner } from './ConnectorStatusBadge';
import { AUTH, CAP, connectionState, connectionSubtitle, formatWhen, hasCap, isConnectable } from './connectorState';

const cardCls = 'bg-white border border-slate-200 rounded-2xl p-5 shadow-xs flex flex-col gap-3 min-w-0';
const linkBtn = 'text-xs font-semibold disabled:opacity-50 inline-flex items-center gap-1';

/** A saved connection (one DataSource). */
export function ConnectionCard({ connection, spec, busy, onOpen, onTest, onReauth }) {
  const state = connectionState(connection, busy);
  const action = busy[connection.id];
  const canReauth = spec && spec.available && [AUTH.CREDENTIALS, AUTH.OAUTH2].includes(spec.auth_type);

  return (
    <article className={cardCls} aria-labelledby={`conn-${connection.id}-name`}>
      <div className="flex items-start justify-between gap-2">
        <div className="w-10 h-10 rounded-xl bg-slate-50 border border-slate-200 flex items-center justify-center shrink-0">
          <ConnectorLogo connectorId={connection.connector_id} size={24} />
        </div>
        <ConnectorStatusBadge state={state} />
      </div>
      <div className="min-w-0">
        <h4 id={`conn-${connection.id}-name`} className="font-bold text-slate-900 text-sm truncate">{connection.name}</h4>
        <p className="text-[11px] text-slate-500 font-mono truncate">{connectionSubtitle(connection)}</p>
        {['error', 'auth_required'].includes(connection.status) && connection.status_detail && (
          <p className={`text-[11px] mt-1 line-clamp-2 ${connection.status === 'auth_required' ? 'text-amber-800' : 'text-rose-600'}`}>
            {connection.status_detail}
          </p>
        )}
      </div>
      <div className="mt-auto pt-3 border-t border-slate-100 flex items-center justify-between gap-2 text-xs">
        <span className="text-slate-500 truncate">
          {connection.dataset_count} dataset{connection.dataset_count === 1 ? '' : 's'}
          {connection.schedule?.last_run && ` · synced ${formatWhen(connection.schedule.last_run)}`}
        </span>
        <div className="flex items-center gap-3 shrink-0">
          {connection.status === 'auth_required' && canReauth ? (
            <button type="button" onClick={() => onReauth(connection)} className={`${linkBtn} text-amber-700 hover:text-amber-900`}>
              Re-authenticate
            </button>
          ) : (
            connection.status !== 'connected' && hasCap(spec, CAP.TEST) && (
              <button type="button" onClick={() => onTest(connection)} disabled={!!action} className={`${linkBtn} text-blue-600 hover:text-blue-700`}>
                {action === 'test' && <Spinner />}
                {action === 'test' ? 'Testing…' : 'Retry'}
              </button>
            )
          )}
          <button
            type="button"
            onClick={() => onOpen(connection)}
            className={`${linkBtn} text-slate-700 hover:text-slate-900`}
            aria-label={`Manage ${connection.name}`}
          >
            Manage
          </button>
        </div>
      </div>
    </article>
  );
}

/** A connector type from the catalog. */
export function CatalogCard({ spec, connecting, disconnected, onConnect }) {
  const count = spec.connections.length;
  const connectable = isConnectable(spec);
  const planned = spec.status === 'planned';

  let state = 'not_connected';
  if (planned) state = 'planned';
  else if (connecting) state = 'connecting';
  else if (!spec.available) state = 'unavailable';
  else if (count > 0) state = 'connected';
  else if (disconnected) state = 'disconnected';

  const label = state === 'connected' && count > 1 ? `${count} connected` : undefined;
  const ctaLabel = spec.auth_type === AUTH.LEDGER ? 'Set up in Monthly close' :
    spec.auth_type === AUTH.FILE_UPLOAD
      ? count > 0 ? 'Upload another' : 'Upload a file'
      : count > 0 ? 'Add another' : disconnected ? 'Reconnect' : 'Connect';

  return (
    <article className={`${cardCls} ${planned ? 'bg-slate-50/60 border-dashed' : ''}`} aria-labelledby={`spec-${spec.id}-name`}>
      <div className="flex items-start justify-between gap-2">
        <div className={`w-10 h-10 rounded-xl bg-slate-50 border border-slate-200 flex items-center justify-center shrink-0 ${planned ? 'opacity-70' : ''}`}>
          <ConnectorLogo connectorId={spec.id} size={24} />
        </div>
        <ConnectorStatusBadge state={state} label={label} />
      </div>
      <div className="min-w-0">
        <h4 id={`spec-${spec.id}-name`} className="font-bold text-slate-900 text-sm">{spec.name}</h4>
        <p className="text-xs text-slate-500 mt-0.5 leading-relaxed">{spec.description}</p>
        {!spec.available && !planned && spec.unavailable_reason && (
          <p className="text-[11px] text-slate-400 mt-1.5">{spec.unavailable_reason}</p>
        )}
      </div>
      <div className="mt-auto pt-3 border-t border-slate-100 flex items-center justify-between gap-2">
        <span className="text-[11px] text-slate-400">
          {planned ? 'On the roadmap — not yet available' : spec.auth_type === AUTH.LEDGER ? 'Set up from Monthly close' : spec.auth_type === AUTH.OAUTH2 ? 'Secure sign-in with provider' : spec.auth_type === AUTH.FILE_UPLOAD ? 'CSV or Excel' : 'Host & credentials'}
        </span>
        {!planned && (
          <button
            type="button"
            onClick={() => onConnect(spec)}
            disabled={!connectable || connecting}
            aria-label={`${ctaLabel}: ${spec.name}`}
            className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-blue-600 hover:bg-blue-700 text-white disabled:bg-slate-200 disabled:text-slate-500 inline-flex items-center gap-1.5 shrink-0"
          >
            {connecting && <Spinner />}
            {connecting ? 'Connecting…' : ctaLabel}
          </button>
        )}
      </div>
    </article>
  );
}
