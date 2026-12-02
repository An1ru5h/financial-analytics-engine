import React, { useCallback, useEffect, useState } from 'react';
import { API_ENDPOINTS, apiFetch } from '../../config/api';
import { UploadDialog } from './InputsPanel';
import { fmtWhen, monthLabel } from './format';

const FY_FIELD = ['fiscal_year_start_month', 'Fiscal year starts in month', '1 = January', 'number', false];

// [key, label, hint, input type, required]
const ERPS = {
  netsuite: {
    name: 'NetSuite',
    endpoint: () => API_ENDPOINTS.closeNetsuite,
    intro: 'Read-only, with token-based authentication. In NetSuite, an administrator creates an integration record (Token-based Authentication on, consumer key and secret) and an access token for a role that can log in with access tokens, use REST web services and SuiteAnalytics, and view accounts and transactions.',
    fields: [
      ['account_id', 'Account ID', 'e.g. 1234567 or 1234567_SB1', 'text', true],
      ['consumer_key', 'Consumer key', 'From the integration record', 'password', true],
      ['consumer_secret', 'Consumer secret', '', 'password', true],
      ['token_id', 'Token ID', 'From the access token for a read-only role', 'password', true],
      ['token_secret', 'Token secret', '', 'password', true],
      ['subsidiary_id', 'Subsidiary ID (optional)', 'Close one subsidiary of a OneWorld account', 'text', false],
    ],
  },
  sage_intacct: {
    name: 'Sage Intacct',
    endpoint: () => API_ENDPOINTS.closeErp('sage-intacct'),
    intro: 'Read-only, over Intacct Web Services. Your Intacct administrator authorises the sender ID for your company and creates a Web Services user with read-only General Ledger permissions. For a multi-entity company, enter the entity to close.',
    fields: [
      ['sender_id', 'Web Services sender ID', '', 'text', true],
      ['sender_password', 'Sender password', '', 'password', true],
      ['company_id', 'Company ID', '', 'text', true],
      ['user_id', 'Web Services user ID', '', 'text', true],
      ['user_password', 'User password', '', 'password', true],
      ['entity_id', 'Entity ID (optional)', 'Close one entity of a multi-entity company', 'text', false],
      FY_FIELD,
    ],
  },
  business_central: {
    name: 'Business Central',
    endpoint: () => API_ENDPOINTS.closeErp('business-central'),
    intro: 'Business Central online. Register an app in Microsoft Entra ID with the Business Central API permission and admin consent, then add it on the "Microsoft Entra Applications" page in Business Central with the D365 READ permission set. Sidwell only sends read requests.',
    fields: [
      ['tenant_id', 'Tenant ID or domain', 'e.g. contoso.onmicrosoft.com', 'text', true],
      ['client_id', 'Application (client) ID', '', 'text', true],
      ['client_secret', 'Client secret', '', 'password', true],
      ['environment', 'Environment', 'e.g. Production', 'text', true],
      ['company_id', 'Company ID', 'The company’s GUID', 'text', true],
      FY_FIELD,
    ],
    defaults: { environment: 'Production' },
  },
  sap_business_one: {
    name: 'SAP Business One',
    endpoint: () => API_ENDPOINTS.closeErp('sap-business-one'),
    intro: 'Through the SAP Business One Service Layer. Use a B1 user with read-only authorisations for the chart of accounts and journal entries. The Service Layer must be reachable over HTTPS with a valid certificate.',
    fields: [
      ['service_layer_url', 'Service Layer address', 'https://b1.example.com:50000/b1s/v1', 'text', true],
      ['company_db', 'Company database', 'e.g. SBODEMOUS', 'text', true],
      ['username', 'User', '', 'text', true],
      ['password', 'Password', '', 'password', true],
    ],
  },
  sap_s4hana: {
    name: 'SAP S/4HANA',
    endpoint: () => API_ENDPOINTS.closeErp('sap-s4hana'),
    intro: 'Through SAP’s released OData APIs for GL accounts and journal entry items. Your basis team creates a communication user that can read them. One connection closes one company code.',
    fields: [
      ['host_url', 'API host', 'https://my000000-api.s4hana.cloud.sap', 'text', true],
      ['username', 'Communication user', '', 'text', true],
      ['password', 'Password', '', 'password', true],
      ['company_code', 'Company code', 'e.g. 1010', 'text', true],
      ['chart_of_accounts', 'Chart of accounts', 'e.g. YCOA', 'text', false],
      ['ledger', 'Ledger', 'e.g. 0L', 'text', false],
      FY_FIELD,
    ],
    defaults: { chart_of_accounts: 'YCOA', ledger: '0L' },
  },
};

function Field({ id, label, hint, type, value, onChange, required }) {
  return (
    <label htmlFor={id} className="block text-xs text-slate-600 space-y-1">
      <span className="font-semibold">{label}{required ? '' : ''}</span>
      <input id={id} type={type} value={value} onChange={(e) => onChange(e.target.value)} autoComplete={type === 'password' ? 'new-password' : 'off'}
        placeholder={hint} className="w-full text-sm border border-slate-300 rounded-lg px-3 py-2 bg-white text-slate-900" />
    </label>
  );
}

function ErpForm({ erp, onConnected, onCancel }) {
  const cfg = ERPS[erp];
  const [values, setValues] = useState({ name: cfg.name, ...(cfg.defaults || {}) });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const set = (k) => (v) => setValues((cur) => ({ ...cur, [k]: v }));
  const ready = cfg.fields.every(([k, , , , req]) => !req || String(values[k] || '').trim());
  const connect = async (e) => {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const body = {};
      cfg.fields.concat([['name', '', '', 'text']]).forEach(([k, , , type]) => {
        const v = String(values[k] || '').trim();
        if (v) body[k] = type === 'number' ? Number(v) : v;
      });
      const res = await apiFetch(cfg.endpoint(), { method: 'POST', body });
      onConnected(res);
    } catch (x) {
      setError(x.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={connect} className="space-y-3">
      <h3 className="text-sm font-semibold text-slate-900">Connect {cfg.name}</h3>
      <p className="text-xs text-slate-600 leading-relaxed">
        {cfg.intro} Sidwell tests the connection before saving it, and stores the credentials encrypted.
      </p>
      <Field id={`${erp}-name`} label="Connection name" type="text" value={values.name || ''} onChange={set('name')} />
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        {cfg.fields.map(([k, label, hint, type, req]) => (
          <Field key={k} id={`${erp}-${k}`} label={label} hint={hint} type={type} value={values[k] || ''} onChange={set(k)} required={req} />
        ))}
      </div>
      {error && <p role="alert" className="text-sm rounded-lg px-3 py-2 bg-rose-50 border border-rose-200 text-rose-900">{error}</p>}
      <div className="flex gap-2">
        <button type="submit" disabled={!ready || busy}
          className="text-sm font-semibold px-4 py-2.5 rounded-xl bg-slate-900 text-white disabled:bg-slate-300">
          {busy ? 'Testing the connection…' : 'Test and connect'}
        </button>
        <button type="button" onClick={onCancel} className="text-sm font-semibold px-4 py-2.5 rounded-xl text-slate-700 hover:bg-slate-100">Back</button>
      </div>
    </form>
  );
}

function FileLedgerForm({ onCreated, onCancel }) {
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const create = async (e) => {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      onCreated(await apiFetch(API_ENDPOINTS.closeLedgerFileCreate, { method: 'POST', body: { name: name.trim() } }));
    } catch (x) {
      setError(x.message);
      setBusy(false);
    }
  };
  return (
    <form onSubmit={create} className="space-y-3">
      <p className="text-xs text-slate-600 leading-relaxed">
        Works with any ERP. Export reports you already produce: the trial balance at month end, the general ledger
        detail for the month (the month before too, if you can) and your chart of accounts. Sidwell reads them, shows
        you how, and closes on them.
      </p>
      <Field id="fl-name" label="Company or ledger name" hint="e.g. Acme Inc. (NetSuite export)" type="text" value={name} onChange={setName} />
      {error && <p role="alert" className="text-sm rounded-lg px-3 py-2 bg-rose-50 border border-rose-200 text-rose-900">{error}</p>}
      <div className="flex gap-2">
        <button type="submit" disabled={!name.trim() || busy}
          className="text-sm font-semibold px-4 py-2.5 rounded-xl bg-slate-900 text-white disabled:bg-slate-300">Create and upload files</button>
        <button type="button" onClick={onCancel} className="text-sm font-semibold px-4 py-2.5 rounded-xl text-slate-700 hover:bg-slate-100">Back</button>
      </div>
    </form>
  );
}

/**
 * Choose how to bring a ledger in: QuickBooks (via Connectors), NetSuite, or
 * uploaded exports from any ERP. `onReady(sourceId)` fires once one exists.
 */
export default function LedgerSetup({ onReady, onOpenConnectors, onCancel }) {
  const [mode, setMode] = useState(null);
  const options = [
    { id: 'files', title: 'Upload ledger exports', detail: 'Any ERP. A trial balance and the GL detail, as CSV or Excel. Start here for a side-by-side trial.', tag: 'Fastest' },
    { id: 'netsuite', title: 'Connect NetSuite', detail: 'Read-only, token-based authentication. Pulls accounts and posting lines by period.' },
    { id: 'sage_intacct', title: 'Connect Sage Intacct', detail: 'Read-only Web Services user. Chart of accounts and GL detail, per entity.' },
    { id: 'business_central', title: 'Connect Business Central', detail: 'Dynamics 365 Business Central online, through a Microsoft Entra app.' },
    { id: 'sap_business_one', title: 'Connect SAP Business One', detail: 'Through the Service Layer, with a read-only B1 user.' },
    { id: 'sap_s4hana', title: 'Connect SAP S/4HANA', detail: 'One company code, through SAP’s released OData read APIs.' },
    { id: 'quickbooks', title: 'Connect QuickBooks Online', detail: 'Sign in with Intuit from the Connectors page.' },
  ];
  return (
    <section className="max-w-3xl space-y-4">
      {!mode && (
        <>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            {options.map((o) => (
              <button key={o.id} type="button"
                onClick={() => (o.id === 'quickbooks' ? onOpenConnectors && onOpenConnectors() : setMode(o.id))}
                className="text-left border border-slate-200 rounded-2xl p-4 bg-white hover:border-slate-400 transition-colors">
                <span className="flex items-center justify-between gap-2">
                  <span className="text-sm font-semibold text-slate-900">{o.title}</span>
                  {o.tag && <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-800">{o.tag}</span>}
                </span>
                <span className="block text-xs text-slate-600 mt-1.5 leading-relaxed">{o.detail}</span>
              </button>
            ))}
          </div>
          {onCancel && <button type="button" onClick={onCancel} className="text-sm font-semibold text-slate-600 hover:text-slate-900">Cancel</button>}
        </>
      )}
      {ERPS[mode] && <ErpForm key={mode} erp={mode} onCancel={() => setMode(null)} onConnected={(res) => onReady(res.id)} />}
      {mode === 'files' && <FileLedgerForm onCancel={() => setMode(null)} onCreated={(res) => onReady(res.id)} />}
    </section>
  );
}

/**
 * For a ledger made of uploaded exports: which trial balances and GL months
 * are on file, and buttons to add more. `month` is the close being looked at,
 * so the panel can say what's still missing for it.
 */
export function LedgerFilesPanel({ sourceId, month, editable, onChanged }) {
  const [ledger, setLedger] = useState(null);
  const [open, setOpen] = useState(null);
  const [error, setError] = useState(null);
  const load = useCallback(() => apiFetch(API_ENDPOINTS.closeLedgerFiles(sourceId)).then(setLedger).catch((e) => setError(e.message)), [sourceId]);
  useEffect(() => { load(); }, [load]);
  if (!ledger) return error ? <p role="alert" className="text-sm text-rose-700">{error}</p> : null;

  const prior = (() => { const d = new Date(`${month}-01T00:00:00`); d.setMonth(d.getMonth() - 1); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`; })();
  const missing = [
    !ledger.gl_months.includes(month) && `GL detail for ${monthLabel(month)}`,
    !ledger.trial_balance_months.includes(month) && `the trial balance at the end of ${monthLabel(month)}`,
  ].filter(Boolean);
  const advisable = !ledger.trial_balance_months.includes(prior) && !missing.length
    ? `Add the trial balance at the end of ${monthLabel(prior)} too, so the cash roll-forward is an independent check.` : null;
  const types = ledger.type_sources || {};
  const untyped = (types.guessed || 0) + (types.unknown || 0);
  const KIND_LABEL = { trial_balance: 'Trial balance', gl_detail: 'GL detail', chart_of_accounts: 'Chart of accounts' };
  const ROWS_LABEL = { trial_balance: 'accounts', gl_detail: 'lines', chart_of_accounts: 'accounts' };
  const remove = async (f) => {
    try { setLedger(await apiFetch(API_ENDPOINTS.closeLedgerFileDelete(sourceId, f.id), { method: 'DELETE' })); onChanged && onChanged(); }
    catch (e) { setError(e.message); }
  };

  return (
    <section aria-labelledby="lf-h" className="border border-slate-200 rounded-2xl p-4 bg-white space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="lf-h" className="text-sm font-semibold text-slate-900">Ledger files <span className="font-normal text-slate-500">· {ledger.name}</span></h2>
        {editable && (
          <div className="flex gap-2">
            {['trial_balance', 'gl_detail', 'chart_of_accounts'].map((k) => (
              <button key={k} type="button" onClick={() => setOpen(k)}
                className="text-xs font-semibold px-3 py-2 rounded-lg border border-slate-300 text-slate-800 hover:bg-slate-900 hover:text-white hover:border-slate-900 transition-colors">
                {{ trial_balance: 'Upload trial balance', gl_detail: 'Upload GL detail', chart_of_accounts: 'Upload chart of accounts' }[k]}
              </button>
            ))}
          </div>
        )}
      </div>
      {missing.length > 0 && (
        <p className="text-xs rounded-lg px-3 py-2 bg-amber-50 border border-amber-200 text-amber-900">
          To close {monthLabel(month)}, upload {missing.join(' and ')}.
        </p>
      )}
      {advisable && <p className="text-xs text-slate-600">{advisable}</p>}
      {untyped > 0 && (
        <p className="text-xs rounded-lg px-3 py-2 bg-amber-50 border border-amber-200 text-amber-900">
          {types.guessed ? `The type of ${types.guessed} account${types.guessed === 1 ? '' : 's'} was guessed from names and numbers` : ''}
          {types.guessed && types.unknown ? '; ' : ''}
          {types.unknown ? `${types.unknown} account${types.unknown === 1 ? ' has' : 's have'} no type and stay out of the P&L` : ''}.
          {' '}{ledger.has_chart ? 'Your chart of accounts doesn’t list them by number or name.' : 'Upload your chart of accounts so every type comes from your ERP.'}
        </p>
      )}
      {ledger.files.length === 0 ? (
        <p className="text-sm text-slate-600">No files yet.</p>
      ) : (
        <ul className="divide-y divide-slate-100 text-sm">
          {ledger.files.map((f) => (
            <li key={f.id} className="py-2 flex flex-wrap items-center justify-between gap-2">
              <span>
                <span className="font-semibold text-slate-900">{KIND_LABEL[f.kind] || f.kind}</span>
                <span className="text-slate-600">{f.month ? ` · ${monthLabel(f.month)}` : ''} · {f.rows} {ROWS_LABEL[f.kind] || 'rows'}</span>
                <span className="block text-xs text-slate-500">{f.filename}{f.uploaded_by ? ` · ${f.uploaded_by}` : ''} · {fmtWhen(f.uploaded_at)}</span>
              </span>
              {editable && (
                <button type="button" onClick={() => remove(f)} className="text-xs font-semibold text-slate-500 hover:text-rose-700">Remove</button>
              )}
            </li>
          ))}
        </ul>
      )}
      {error && <p role="alert" className="text-xs text-rose-700">{error}</p>}
      {open && (
        <UploadDialog kind={open} ledger={ledger} period={open === 'trial_balance' ? { month } : undefined}
          onClose={() => setOpen(null)}
          onSaved={(res) => { setOpen(null); setLedger(res.ledger); onChanged && onChanged(); }} />
      )}
    </section>
  );
}
