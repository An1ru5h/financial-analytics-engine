// Connection-state model for the Connectors tab.
//
// Persisted states come from the backend (DataSource.status). The rest are
// client-side, and only ever describe something the user just did in this
// session: `connecting` while a request is in flight, `disconnected` right
// after a connection was removed.

export const STATES = {
  not_connected: {
    label: 'Not connected',
    badge: 'bg-slate-100 text-slate-600 border-slate-200',
    dot: 'bg-slate-400',
  },
  connecting: {
    label: 'Connecting…',
    badge: 'bg-blue-50 text-blue-700 border-blue-200',
    dot: 'bg-blue-500',
    busy: true,
  },
  connected: {
    label: 'Connected',
    badge: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    dot: 'bg-emerald-500',
  },
  auth_required: {
    label: 'Authentication required',
    badge: 'bg-amber-50 text-amber-800 border-amber-200',
    dot: 'bg-amber-500',
    hint: 'The saved credentials were rejected. Re-authenticate to restore access.',
  },
  error: {
    label: 'Connection error',
    badge: 'bg-rose-50 text-rose-700 border-rose-200',
    dot: 'bg-rose-500',
    hint: 'Sidwell could not reach this source the last time it tried.',
  },
  unverified: {
    label: 'Not verified',
    badge: 'bg-slate-100 text-slate-600 border-slate-200',
    dot: 'bg-slate-400',
    hint: 'This connection has not been tested yet.',
  },
  disconnected: {
    label: 'Disconnected',
    badge: 'bg-slate-100 text-slate-500 border-slate-200',
    dot: 'bg-slate-300',
  },
  planned: {
    label: 'Planned',
    badge: 'bg-violet-50 text-violet-700 border-violet-200',
    dot: 'bg-violet-400',
  },
  unavailable: {
    label: 'Unavailable',
    badge: 'bg-slate-100 text-slate-500 border-slate-200',
    dot: 'bg-slate-300',
  },
};

export const NEEDS_ATTENTION = new Set(['auth_required', 'error', 'unverified']);

export const CAP = {
  TEST: 'test',
  TABLES: 'tables',
  SCHEDULE: 'schedule',
  WRITE: 'write',
  EDIT: 'edit',
  NOTIFY: 'notify',
};

export const AUTH = {
  CREDENTIALS: 'credentials',
  OAUTH2: 'oauth2',
  FILE_UPLOAD: 'file_upload',
  BUILT_IN: 'built_in',
  WEBHOOK: 'webhook',
  LEDGER: 'ledger',
};

/** State of one saved connection, accounting for an in-flight action on it. */
export function connectionState(conn, busy) {
  if (busy && busy[conn.id] === 'test') return 'connecting';
  return STATES[conn.status] ? conn.status : 'unverified';
}

/** Can the user start a connect flow for this connector right now? */
export function isConnectable(spec) {
  return spec.status === 'available' && spec.available && spec.auth_type !== AUTH.BUILT_IN;
}

export function hasCap(spec, cap) {
  return !!spec && (spec.capabilities || []).includes(cap);
}

// Backend timestamps are naive UTC ISO strings.
function parseUtc(iso) {
  if (!iso) return null;
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function formatWhen(iso) {
  const d = parseUtc(iso);
  if (!d) return 'Never';
  const secs = Math.round((Date.now() - d.getTime()) / 1000);
  const abs = Math.abs(secs);
  const fmt = (n, unit) => `${n} ${unit}${n === 1 ? '' : 's'}`;
  let rel;
  if (abs < 45) rel = 'just now';
  else if (abs < 3600) rel = fmt(Math.round(abs / 60), 'minute');
  else if (abs < 86400) rel = fmt(Math.round(abs / 3600), 'hour');
  else if (abs < 86400 * 14) rel = fmt(Math.round(abs / 86400), 'day');
  else return d.toLocaleDateString();
  if (rel === 'just now') return rel;
  return secs >= 0 ? `${rel} ago` : `in ${rel}`;
}

export function formatAbsolute(iso) {
  const d = parseUtc(iso);
  return d ? d.toLocaleString() : '';
}

/** One-line, non-secret summary of where a connection points. */
export function connectionSubtitle(conn) {
  switch (conn.connector_id) {
    case 'postgres':
    case 'mysql':
      return [conn.host, conn.database].filter(Boolean).join(' / ') || '—';
    case 'quickbooks':
      return conn.realm_id ? `Company ${conn.realm_id} · ${conn.environment || 'sandbox'}` : 'QuickBooks company';
    case 'xero':
      return conn.tenant_name || 'Xero organisation';
    case 'file':
      return conn.original_filename || 'Uploaded file';
    case 'sample':
      return 'Built-in demo dataset';
    case 'slack':
      return conn.webhook_hint || 'Incoming webhook';
    case 'netsuite':
    case 'sage_intacct':
    case 'business_central':
    case 'sap_business_one':
    case 'sap_s4hana':
      return 'Ledger for the monthly close';
    default:
      return conn.kind;
  }
}

// Friendly copy for the error codes the QuickBooks OAuth callback returns.
const OAUTH_ERRORS = {
  access_denied: 'You declined access on the QuickBooks consent screen, so nothing was connected.',
  invalid_state: 'That connection request expired or could not be verified. Please start again.',
  token_exchange_failed: "QuickBooks didn't accept the authorization. Please try connecting again.",
  missing_params: 'QuickBooks returned an incomplete response. Please try connecting again.',
};

export function describeOAuthError(code) {
  return OAUTH_ERRORS[code] || 'QuickBooks could not be connected. Please try again.';
}
