import React, { useEffect, useMemo, useState } from 'react';
import { API_ENDPOINTS, apiFetch, apiUpload } from '../../config/api';
import useDialog from './useDialog';
import ConnectorLogo from './ConnectorLogo';
import { Spinner } from './ConnectorStatusBadge';
import { AUTH } from './connectorState';

const MAX_UPLOAD_BYTES = 25 * 1024 * 1024; // matches backend MAX_UPLOAD_BYTES default
const UPLOAD_PATTERN = /\.(csv|xlsx|xls)$/i;
// Same rule the backend enforces: moving a stored password to a new
// host/port/user requires re-entering it.
const CREDENTIAL_BOUND = ['host', 'port', 'username'];
const SLACK_WEBHOOK = /^https:\/\/hooks\.slack\.com\/services\/[A-Za-z0-9]+\/[A-Za-z0-9]+\/[A-Za-z0-9]+$/;

const TITLES = {
  connect: (spec) => `Connect ${spec.name}`,
  reauth: (spec) => `Re-authenticate ${spec.name}`,
  edit: (spec) => `Edit ${spec.name} connection`,
};

function initialValues(spec, connection) {
  const v = {};
  (spec.fields || []).forEach((f) => {
    v[f.key] = f.default != null ? String(f.default) : '';
  });
  if (connection) {
    const fromConn = {
      name: connection.name,
      host: connection.host,
      port: connection.port,
      database: connection.database,
      schema_name: connection.schema,
      username: connection.username,
    };
    Object.entries(fromConn).forEach(([k, val]) => {
      if (k in v && val != null) v[k] = String(val);
    });
  }
  return v;
}

function credentialsMoved(values, connection) {
  if (!connection) return false;
  return CREDENTIAL_BOUND.some((k) => {
    const before = connection[k] == null ? '' : String(connection[k]);
    return (values[k] || '').trim() !== before;
  });
}

function validate(spec, values, mode, connection) {
  const errors = {};
  (spec.fields || []).forEach((f) => {
    const raw = values[f.key] ?? '';
    const val = f.type === 'password' ? raw : raw.trim();
    if (f.required && !val) errors[f.key] = `${f.label} is required.`;
    else if (val && val.length > (f.max_length || 255)) errors[f.key] = `${f.label} is too long.`;
    else if (val && f.type === 'number') {
      const n = Number(val);
      if (!Number.isInteger(n) || n < 1 || n > 65535) errors[f.key] = 'Enter a port between 1 and 65535.';
    }
  });
  if (spec.auth_type === AUTH.WEBHOOK) {
    if (mode === 'reauth') delete errors.name;
    const url = (values.webhook_url || '').trim();
    if (url && !SLACK_WEBHOOK.test(url)) {
      errors.webhook_url = 'Paste the full incoming-webhook URL. It starts with https://hooks.slack.com/services/';
    }
    return errors;
  }
  const needsPassword =
    mode === 'reauth' || (mode === 'edit' && connection?.has_credentials && credentialsMoved(values, connection));
  if (needsPassword && !values.password) {
    errors.password =
      mode === 'reauth'
        ? 'Enter the current password for this database user.'
        : 'Re-enter the password when changing the host, port or username.';
  }
  return errors;
}

function buildConfig(values) {
  const trimmed = (k) => (values[k] || '').trim() || undefined;
  return {
    host: trimmed('host'),
    port: values.port ? Number(values.port) : undefined,
    database: trimmed('database'),
    schema_name: trimmed('schema_name'),
    username: trimmed('username'),
  };
}

/**
 * Connect flow for any catalog connector. The step sequence and form come
 * from the connector's catalog entry (auth_type + fields); nothing in here
 * is specific to one integration.
 *
 * mode: 'connect' (new connection) | 'reauth' (replace rejected credentials
 * or redo OAuth) | 'edit' (change connection settings).
 */
export default function ConnectFlowModal({ isOpen, spec, mode = 'connect', connection, onClose, onComplete, onBusyChange }) {
  const startsWithReview = mode === 'connect' || (mode === 'reauth' && spec?.auth_type === AUTH.OAUTH2);
  const [step, setStep] = useState(startsWithReview ? 'review' : 'auth');
  const [values, setValues] = useState(() => (spec ? initialValues(spec, connection) : {}));
  const [errors, setErrors] = useState({});
  const [busy, setBusy] = useState(null); // 'test' | 'save' | 'redirect' | 'upload'
  const [failure, setFailure] = useState(null); // { message, canSaveAnyway }
  const [testOk, setTestOk] = useState(null);
  const [file, setFile] = useState(null);
  const [savedHook, setSavedHook] = useState(null); // webhook saved; offer a test message

  useEffect(() => {
    if (onBusyChange) onBusyChange(!!busy);
  }, [busy, onBusyChange]);

  const closeIfIdle = () => {
    if (!busy || busy === 'redirect') onClose();
  };
  const ref = useDialog(isOpen, closeIfIdle);

  const fields = useMemo(() => spec?.fields || [], [spec]);
  if (!isOpen || !spec) return null;

  const setField = (k, v) => {
    setValues((cur) => ({ ...cur, [k]: v }));
    setErrors((cur) => ({ ...cur, [k]: undefined }));
    setFailure(null);
    setTestOk(null);
  };

  const checkForm = () => {
    const errs = validate(spec, values, mode, connection);
    setErrors(errs);
    return Object.keys(errs).length === 0;
  };

  // ---- credentials -------------------------------------------------------
  const kind = spec.kinds[0];

  const testOnly = async () => {
    if (!checkForm()) return;
    setBusy('test');
    setFailure(null);
    setTestOk(null);
    try {
      const res = await apiFetch(API_ENDPOINTS.testSource, {
        method: 'POST',
        body: { kind, config: buildConfig(values), password: values.password || null },
      });
      if (res.success) setTestOk(res);
      else setFailure({ message: res.message, canSaveAnyway: false });
    } catch (e) {
      setFailure({ message: e.message, canSaveAnyway: false });
    } finally {
      setBusy(null);
    }
  };

  const createSource = async () => {
    setBusy('save');
    try {
      const res = await apiFetch(API_ENDPOINTS.sources, {
        method: 'POST',
        body: {
          name: (values.name || '').trim() || `${spec.name} — ${(values.database || '').trim()}`,
          kind,
          config: buildConfig(values),
          password: values.password || null,
        },
      });
      const ok = res.test_result ? res.test_result.success : res.status === 'connected';
      onComplete({
        type: ok ? 'success' : 'error',
        text: ok
          ? `Connected '${res.name}'.`
          : `Saved '${res.name}', but it couldn't connect. Open it to retry or update its credentials.`,
        connectionId: res.id,
      });
    } catch (e) {
      setFailure({ message: e.message, canSaveAnyway: false });
    } finally {
      setBusy(null);
    }
  };

  // Connect = test first, save only once it works (or if the user insists).
  const connectCredentials = async () => {
    if (!checkForm()) return;
    setBusy('test');
    setFailure(null);
    let res;
    try {
      res = await apiFetch(API_ENDPOINTS.testSource, {
        method: 'POST',
        body: { kind, config: buildConfig(values), password: values.password || null },
      });
    } catch (e) {
      setBusy(null);
      setFailure({ message: e.message, canSaveAnyway: false });
      return;
    }
    if (!res.success) {
      setBusy(null);
      setFailure({ message: res.message, canSaveAnyway: true });
      return;
    }
    await createSource();
  };

  const updateCredentials = async () => {
    if (!checkForm()) return;
    setBusy('save');
    setFailure(null);
    try {
      const body = { config: buildConfig(values) };
      if (values.name && values.name.trim() !== connection.name) body.name = values.name.trim();
      if (values.password) body.password = values.password;
      const res = await apiFetch(API_ENDPOINTS.sourceById(connection.id), { method: 'PATCH', body });
      const tr = res.test_result;
      if (!tr || tr.success) {
        onComplete({ type: 'success', text: `'${res.name}' is connected.`, connectionId: res.id });
      } else {
        setFailure({
          message: `${res.status === 'auth_required' ? 'The credentials were rejected' : 'Saved, but the connection test failed'}: ${tr.message}`,
          canSaveAnyway: false,
          saved: true,
        });
      }
    } catch (e) {
      setFailure({ message: e.message, canSaveAnyway: false });
    } finally {
      setBusy(null);
    }
  };

  // ---- OAuth ---------------------------------------------------------------
  const startOAuth = async () => {
    setBusy('redirect');
    setFailure(null);
    try {
      const res = await apiFetch(spec.id === 'xero' ? API_ENDPOINTS.xeroConnect : API_ENDPOINTS.quickbooksConnect);
      const target = new URL(res.authorize_url);
      if (target.protocol !== 'https:') throw new Error('The authorization URL was not secure.');
      window.location.assign(target.toString());
    } catch (e) {
      setBusy(null);
      setFailure({ message: e.message || `Could not start the ${spec.name} connection.`, canSaveAnyway: false });
    }
  };

  // ---- Webhook (Slack) -------------------------------------------------------
  const saveWebhook = async () => {
    if (!checkForm()) return;
    setBusy('save');
    setFailure(null);
    try {
      const url = values.webhook_url.trim();
      const res = mode === 'reauth'
        ? await apiFetch(API_ENDPOINTS.slackById(connection.id), { method: 'PUT', body: { webhook_url: url } })
        : await apiFetch(API_ENDPOINTS.slackConnect, {
            method: 'POST',
            body: { name: (values.name || '').trim() || 'Slack', webhook_url: url },
          });
      setValues((cur) => ({ ...cur, webhook_url: '' })); // don't keep the secret in memory
      setSavedHook(res);
      setStep('verify');
    } catch (e) {
      setFailure({ message: e.message });
    } finally {
      setBusy(null);
    }
  };

  const sendTestMessage = async () => {
    setBusy('test');
    setFailure(null);
    try {
      const res = await apiFetch(API_ENDPOINTS.slackTestMessage(savedHook.id), { method: 'POST' });
      if (res.success) {
        onComplete({ type: 'success', text: `Connected '${savedHook.name}'. ${res.message}`, connectionId: savedHook.id });
      } else {
        setFailure({
          message: res.ambiguous ? `${res.message} Check the channel before sending another.` : res.message,
        });
      }
    } catch (e) {
      setFailure({ message: e.message });
    } finally {
      setBusy(null);
    }
  };

  const finishUnverified = () =>
    onComplete({
      type: 'success',
      text: `Saved '${savedHook.name}'. It shows as Not verified until a test message goes through.`,
      connectionId: savedHook.id,
    });

  // ---- File upload ---------------------------------------------------------
  const chooseFile = (e) => {
    const f = e.target.files && e.target.files[0];
    e.target.value = '';
    setFailure(null);
    if (!f) return;
    if (!UPLOAD_PATTERN.test(f.name)) {
      setFile(null);
      setFailure({ message: 'Unsupported file type — choose a .csv, .xlsx or .xls file.' });
      return;
    }
    if (f.size > MAX_UPLOAD_BYTES) {
      setFile(null);
      setFailure({ message: `That file is too large — the limit is ${MAX_UPLOAD_BYTES / (1024 * 1024)}MB.` });
      return;
    }
    setFile(f);
  };

  const upload = async () => {
    if (!file) return;
    setBusy('upload');
    setFailure(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('name', file.name.replace(/\.[^.]+$/, ''));
      const res = await apiUpload(API_ENDPOINTS.uploadDataset, fd);
      onComplete({ type: 'success', text: `Loaded ${res.rows_loaded} rows from '${file.name}'.` });
    } catch (e) {
      setFailure({ message: e.message });
    } finally {
      setBusy(null);
    }
  };

  // ---- render ----------------------------------------------------------------
  const titleId = 'connect-flow-title';
  const inputCls = (k) =>
    `w-full border rounded-lg px-2.5 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500 ${errors[k] ? 'border-rose-300 bg-rose-50/40' : 'border-slate-200'}`;

  const renderReview = () => (
    <div className="space-y-4">
      <p className="text-sm text-slate-600">{spec.description}</p>
      <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4">
        <p className="text-[11px] font-bold uppercase tracking-wider text-slate-400 mb-2">
          {spec.auth_type === AUTH.FILE_UPLOAD ? 'What happens to your file' : 'Sidwell will be able to'}
        </p>
        <ul className="space-y-1.5">
          {spec.permissions.map((p) => (
            <li key={p} className="flex items-start gap-2 text-xs text-slate-700">
              <svg className="w-3.5 h-3.5 mt-0.5 text-emerald-600 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <polyline points="20 6 9 17 4 12" />
              </svg>
              <span>{p}</span>
            </li>
          ))}
        </ul>
      </div>
      {spec.security_note && (
        <p className="text-[11px] text-slate-500 flex items-start gap-1.5">
          <svg className="w-3.5 h-3.5 mt-px shrink-0 text-slate-400" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <rect x="3" y="11" width="18" height="11" rx="2" />
            <path d="M7 11V7a5 5 0 0 1 10 0v4" />
          </svg>
          <span>{spec.security_note}</span>
        </p>
      )}
    </div>
  );

  const renderCredentials = () => (
    <form
      className="space-y-3"
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        if (spec.auth_type === AUTH.WEBHOOK) saveWebhook();
        else if (mode === 'connect') connectCredentials();
        else updateCredentials();
      }}
    >
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        {fields.filter((f) => !(spec.auth_type === AUTH.WEBHOOK && mode === 'reauth' && f.key === 'name')).map((f) => {
          const id = `cf-${f.key}`;
          const wide = ['name', 'host', 'webhook_url'].includes(f.key);
          const keepHint = f.type === 'password' && mode === 'edit' && connection?.has_credentials;
          return (
            <div key={f.key} className={wide ? 'sm:col-span-2' : ''}>
              <label htmlFor={id} className="block text-xs font-semibold text-slate-600 mb-1">
                {f.label}
                {f.required && <span className="text-rose-500" aria-hidden="true"> *</span>}
              </label>
              <input
                id={id}
                name={f.key}
                type={f.type === 'number' ? 'number' : f.type === 'password' ? 'password' : 'text'}
                inputMode={f.type === 'number' ? 'numeric' : undefined}
                min={f.type === 'number' ? 1 : undefined}
                max={f.type === 'number' ? 65535 : undefined}
                maxLength={f.max_length || 255}
                autoComplete={f.type === 'password' ? 'new-password' : 'off'}
                spellCheck={false}
                value={values[f.key] ?? ''}
                onChange={(e) => setField(f.key, e.target.value)}
                placeholder={keepHint ? 'Leave blank to keep the saved password' : f.placeholder || ''}
                aria-invalid={!!errors[f.key]}
                aria-describedby={errors[f.key] ? `${id}-err` : f.help ? `${id}-help` : undefined}
                className={inputCls(f.key)}
                data-autofocus={(mode === 'reauth' && f.type === 'password') || (mode !== 'reauth' && f === fields[0]) ? true : undefined}
              />
              {errors[f.key] ? (
                <p id={`${id}-err`} className="text-[11px] text-rose-600 mt-1">{errors[f.key]}</p>
              ) : f.help ? (
                <p id={`${id}-help`} className="text-[11px] text-slate-400 mt-1">{f.help}</p>
              ) : null}
            </div>
          );
        })}
      </div>
      {spec.security_note && <p className="text-[11px] text-slate-400">{spec.security_note}</p>}
      {/* Enter submits; the visible buttons live in the footer. */}
      <button type="submit" className="sr-only" tabIndex={-1}>Submit</button>
    </form>
  );

  const renderOAuth = () => (
    <div className="space-y-3 text-sm text-slate-600">
      <p>
        {spec.id === 'xero'
          ? <>You&rsquo;ll be sent to Xero to sign in and choose which organisations to share. Each one becomes its own ledger, ready for the close or a consolidation group.</>
          : <>You&rsquo;ll be sent to Intuit to sign in and choose which QuickBooks company to share.</>}
        {' '}When you approve, you&rsquo;ll come straight back here.
      </p>
      {mode === 'reauth' && connection && (
        <p className="text-xs text-slate-500">
          Choose the same company ({connection.realm_id}) to restore <strong>{connection.name}</strong> — its datasets and sync
          schedule are kept.
        </p>
      )}
    </div>
  );

  const renderUpload = () => (
    <div className="space-y-3">
      <label
        className={`flex flex-col items-center justify-center gap-1.5 border-2 border-dashed rounded-xl p-6 text-center cursor-pointer transition-colors focus-within:ring-2 focus-within:ring-blue-500 ${file ? 'border-emerald-300 bg-emerald-50/40' : 'border-slate-300 hover:border-slate-400 bg-slate-50/50'}`}
      >
        <span className="text-sm font-semibold text-slate-800">{file ? file.name : 'Choose a CSV or Excel file'}</span>
        <span className="text-[11px] text-slate-500">
          {file ? `${(file.size / 1024).toFixed(0)} KB · ready to upload` : `.csv, .xlsx or .xls · up to ${MAX_UPLOAD_BYTES / (1024 * 1024)}MB`}
        </span>
        <input type="file" accept=".csv,.xlsx,.xls" className="sr-only" onChange={chooseFile} disabled={!!busy} aria-label="Choose a CSV or Excel file" data-autofocus />
      </label>
    </div>
  );

  const authBody = () => {
    switch (spec.auth_type) {
      case AUTH.CREDENTIALS: return renderCredentials();
      case AUTH.OAUTH2: return renderOAuth();
      case AUTH.FILE_UPLOAD: return renderUpload();
      case AUTH.WEBHOOK: return renderCredentials();
      default: return <p className="text-sm text-slate-500">This connector can&rsquo;t be connected from here.</p>;
    }
  };

  const primary = () => {
    if (step === 'review') {
      return { label: 'Continue', onClick: () => setStep('auth') };
    }
    if (step === 'verify') {
      return { label: busy === 'test' ? 'Sending…' : 'Send test message', onClick: sendTestMessage };
    }
    switch (spec.auth_type) {
      case AUTH.CREDENTIALS:
        if (mode === 'connect') {
          return {
            label: busy === 'test' ? 'Testing connection…' : busy === 'save' ? 'Saving…' : 'Connect',
            onClick: connectCredentials,
          };
        }
        return { label: busy === 'save' ? 'Saving & testing…' : 'Save & test', onClick: updateCredentials };
      case AUTH.OAUTH2:
        return { label: busy === 'redirect' ? `Redirecting to ${spec.id === 'xero' ? 'Xero' : 'QuickBooks'}…` : `Continue to ${spec.id === 'xero' ? 'Xero' : 'QuickBooks'}`, onClick: startOAuth };
      case AUTH.FILE_UPLOAD:
        return { label: busy === 'upload' ? 'Uploading…' : 'Upload', onClick: upload, disabled: !file };
      case AUTH.WEBHOOK:
        return { label: busy === 'save' ? 'Saving…' : 'Save webhook', onClick: saveWebhook };
      default:
        return null;
    }
  };
  const action = primary();

  return (
    <div className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-slate-900/50 backdrop-blur-xs sm:p-4" onClick={closeIfIdle}>
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-busy={!!busy}
        className="bg-white w-full sm:max-w-lg max-h-[92vh] flex flex-col rounded-t-2xl sm:rounded-2xl shadow-2xl border border-slate-200"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-5 sm:px-6 pt-5 pb-4 border-b border-slate-100 flex items-start gap-3">
          <div className="w-10 h-10 rounded-xl bg-slate-50 border border-slate-200 flex items-center justify-center shrink-0">
            <ConnectorLogo connectorId={spec.id} size={24} />
          </div>
          <div className="flex-1 min-w-0">
            <h3 id={titleId} className="font-bold text-slate-900 leading-tight">{TITLES[mode](spec)}</h3>
            {startsWithReview && (
              <p className="text-[11px] text-slate-400 mt-0.5">
                {spec.auth_type === AUTH.WEBHOOK
                  ? `Step ${step === 'review' ? 1 : step === 'auth' ? 2 : 3} of 3 · ${step === 'review' ? 'Review access' : step === 'auth' ? 'Add webhook' : 'Verify delivery'}`
                  : `Step ${step === 'review' ? 1 : 2} of 2 · ${step === 'review' ? 'Review access' : spec.auth_type === AUTH.FILE_UPLOAD ? 'Choose file' : 'Authorize'}`}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={closeIfIdle}
            disabled={!!busy && busy !== 'redirect'}
            aria-label="Close"
            className="p-1.5 -mr-1.5 text-slate-400 hover:text-slate-700 hover:bg-slate-100 rounded-lg disabled:opacity-40"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></svg>
          </button>
        </div>

        {/* Body */}
        <div className="px-5 sm:px-6 py-4 overflow-y-auto space-y-4">
          {step === 'review' ? renderReview() : step === 'verify' ? (
            <div className="space-y-3 text-sm text-slate-600">
              <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800">
                Webhook saved and encrypted. Nothing has been posted yet.
              </div>
              <p>
                Send one short test message to confirm Sidwell can deliver to this channel. Until then the connection shows
                as <strong>Not verified</strong>. Workflows can still use it, but their posts may fail.
              </p>
            </div>
          ) : authBody()}

          <div aria-live="polite">
            {testOk && (
              <div className="text-xs rounded-lg p-3 border bg-emerald-50 border-emerald-200 text-emerald-800">
                ✓ {testOk.message}
                {testOk.latency_ms != null && <span className="ml-1 font-mono">({testOk.latency_ms}ms)</span>}
              </div>
            )}
          </div>
          <div aria-live="assertive">
            {failure && (
              <div role="alert" className="text-xs rounded-lg p-3 border bg-rose-50 border-rose-200 text-rose-800 space-y-2">
                <p className="font-semibold">
                  {step === 'verify' ? "The test message didn't go through" : spec.auth_type === AUTH.CREDENTIALS && !failure.saved ? "Couldn't connect" : 'Something went wrong'}
                </p>
                <p className="break-words">{failure.message}</p>
                {failure.canSaveAnyway && (
                  <p className="text-rose-700/80">
                    Check the details and try again, or save the connection anyway and fix it later from its settings.
                  </p>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Footer */}
        <div className="px-5 sm:px-6 py-4 border-t border-slate-100 flex flex-wrap items-center justify-end gap-2">
          {step === 'verify' && (
            <button
              type="button"
              onClick={finishUnverified}
              disabled={!!busy}
              className="mr-auto px-3 py-2 text-xs font-semibold text-slate-500 hover:text-slate-800 rounded-lg disabled:opacity-40"
            >
              Do this later
            </button>
          )}
          {step === 'auth' && startsWithReview && (
            <button
              type="button"
              onClick={() => { setStep('review'); setFailure(null); }}
              disabled={!!busy}
              className="mr-auto px-3 py-2 text-xs font-semibold text-slate-500 hover:text-slate-800 rounded-lg disabled:opacity-40"
            >
              Back
            </button>
          )}
          {step === 'auth' && spec.auth_type === AUTH.CREDENTIALS && mode === 'connect' && (
            <button
              type="button"
              onClick={failure?.canSaveAnyway ? createSource : testOnly}
              disabled={!!busy}
              className="px-3 py-2 text-xs font-semibold bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg disabled:opacity-50"
            >
              {failure?.canSaveAnyway ? (busy === 'save' ? 'Saving…' : 'Save anyway') : busy === 'test' ? 'Testing…' : 'Test connection'}
            </button>
          )}
          {action && (
            <button
              type="button"
              onClick={action.onClick}
              disabled={!!busy || action.disabled}
              className="px-4 py-2 text-xs font-semibold bg-blue-600 hover:bg-blue-700 text-white rounded-lg disabled:opacity-60 flex items-center gap-1.5"
            >
              {busy && <Spinner />}
              <span>{failure && !failure.canSaveAnyway && step === 'auth' && !busy ? 'Try again' : action.label}</span>
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
