import React, { useEffect, useRef, useState } from 'react';
import { API_ENDPOINTS, apiDownload, apiFetch, apiUpload } from '../../config/api';
import { fmtExact, fmtWhen, monthLabel } from './format';

const KIND = {
  bank: {
    title: 'Bank statement',
    upload: 'Upload bank statement',
    help: 'Export the month from your bank portal as CSV or Excel. Sidwell finds the date, description and amount columns; check them below.',
    fields: [
      ['date', 'Date'],
      ['description', 'Description'],
      ['amount', 'Amount (one column)'],
      ['debit', 'Money out'],
      ['credit', 'Money in'],
      ['balance', 'Running balance'],
    ],
    footer: 'Using the file re-runs the close with it. The demo statement is replaced for this month only.',
  },
  budget: {
    title: 'Budget',
    upload: 'Upload budget',
    help: 'A sheet with one row per account and a column for this month (a column per month is fine). Account names are matched to your ledger.',
    fields: [
      ['account', 'Account name'],
      ['account_id', 'Account ID (optional)'],
      ['amount', 'Budget for the month'],
    ],
    template: 'budget',
    footer: 'Using the file re-runs the close with it. The demo budget is replaced for this month only.',
  },
  signoff: {
    title: "Your team's signed-off close",
    upload: 'Upload signed-off numbers',
    help: "For a month your team already closed: one row per account with the final number you signed off, and your commentary if you have it. Sidwell puts its own numbers and explanations next to yours.",
    fields: [
      ['account', 'Account name'],
      ['account_id', 'Account ID (optional)'],
      ['amount', 'Signed-off actual'],
      ['comment', 'Your commentary (optional)'],
    ],
    footer: 'Comparing needs no re-run. Your file is kept for this month only and can be removed at any time.',
  },
  trial_balance: {
    title: 'Trial balance',
    upload: 'Upload trial balance',
    help: "Export the trial balance at a month end from your ERP. Sidwell needs each account's number or name and its debit and credit. If the export has no account type column (most don't), add your chart of accounts too.",
    fields: [
      ['number', 'Account number'],
      ['name', 'Account name'],
      ['type', 'Account type'],
      ['debit', 'Debit'],
      ['credit', 'Credit'],
      ['balance', 'Balance (one column)'],
    ],
    template: 'trial_balance',
    footer: 'A new trial balance for the same month end replaces the old one.',
  },
  gl_detail: {
    title: 'GL detail',
    upload: 'Upload GL detail',
    help: 'Export the general ledger detail (one row per posting line) for the month, and ideally the month before. Exports that list the account as a heading above its lines work too.',
    fields: [
      ['date', 'Date'],
      ['number', 'Account number'],
      ['account', 'Account'],
      ['debit', 'Debit'],
      ['credit', 'Credit'],
      ['amount', 'Amount (one column)'],
      ['txn_type', 'Transaction type'],
      ['doc_number', 'Document number'],
      ['name', 'Customer / vendor'],
      ['memo', 'Memo'],
    ],
    template: 'gl_detail',
    footer: 'Lines are stored by month; months already on file are replaced by this upload.',
  },
  chart_of_accounts: {
    title: 'Chart of accounts',
    upload: 'Upload chart of accounts',
    help: "Export your chart of accounts (QuickBooks: Account List; NetSuite, Xero, Business Central: Chart of Accounts). Sidwell takes each account's type from it, so nothing about the P&L or the bank match is guessed.",
    fields: [
      ['number', 'Account number'],
      ['name', 'Account name'],
      ['type', 'Account type'],
    ],
    template: 'chart_of_accounts',
    footer: 'One chart per ledger; a new upload replaces the old one. It applies to every trial balance on file.',
  },
};

const LEDGER_KINDS = ['trial_balance', 'gl_detail', 'chart_of_accounts'];

const SOURCE_LABEL = { file: '', chart: ' (chart)', section: ' (heading)', guessed: ' (guessed)', unknown: '' };

function lastFullMonthIso() {
  const d = new Date();
  d.setDate(1);
  d.setMonth(d.getMonth() - 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

function Pill({ tone, children }) {
  return <span className={`text-[11px] font-semibold px-2 py-0.5 rounded-full whitespace-nowrap ${tone}`}>{children}</span>;
}

function Issues({ issues }) {
  if (!issues?.length) return null;
  return (
    <ul className="space-y-1.5">
      {issues.map((i, n) => (
        <li key={n} className={`text-xs rounded-lg px-3 py-2 border ${
          i.level === 'error' ? 'bg-rose-50 border-rose-200 text-rose-900'
            : i.level === 'info' ? 'bg-slate-50 border-slate-200 text-slate-700' : 'bg-amber-50 border-amber-200 text-amber-900'}`}>
          {i.message}
        </li>
      ))}
    </ul>
  );
}

function Stat({ label, value }) {
  return (
    <div>
      <dt className="text-[11px] text-slate-500">{label}</dt>
      <dd className="text-sm font-semibold text-slate-900 tabular-nums">{value ?? '—'}</dd>
    </div>
  );
}

/**
 * Pick a file, see how Sidwell read it (columns, totals, problems), correct the
 * column choices if needed, then use it. Every change re-reads the file on the
 * server; nothing is saved until "Use this file".
 */
export function UploadDialog({ kind, period, ledger, onClose, onSaved }) {
  const k = KIND[kind];
  const isLedger = LEDGER_KINDS.includes(kind);
  const [file, setFile] = useState(null);
  const [mapping, setMapping] = useState(null);
  const [accountId, setAccountId] = useState('');
  const [closing, setClosing] = useState('');
  const [tbMonth, setTbMonth] = useState(period?.month || lastFullMonthIso());
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const dialogRef = useRef(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    dialogRef.current?.querySelector('input,button')?.focus();
    const onKey = (e) => { if (e.key === 'Escape') closeRef.current(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const send = async (save, overrides = {}) => {
    const f = overrides.file ?? file;
    if (!f) return null;
    const form = new FormData();
    form.append('file', f);
    const m = overrides.mapping !== undefined ? overrides.mapping : mapping;
    if (m) form.append('mapping', JSON.stringify(m));
    const acct = overrides.accountId !== undefined ? overrides.accountId : accountId;
    if (kind === 'bank' && acct) form.append('account_id', acct);
    const bal = overrides.closing !== undefined ? overrides.closing : closing;
    if (kind === 'bank' && String(bal).trim()) form.append('closing_balance', String(bal).trim());
    if (kind === 'trial_balance') form.append('month', overrides.tbMonth ?? tbMonth);
    form.append('save', save ? 'true' : 'false');
    return apiUpload(isLedger ? API_ENDPOINTS.closeLedgerUpload(ledger.id, kind) : API_ENDPOINTS.closeInput(period.id, kind), form);
  };

  const reread = async (overrides) => {
    setBusy(true); setError(null);
    try {
      const res = await send(false, overrides);
      if (res) {
        setPreview(res.preview);
        setMapping(res.preview.mapping);
        if (kind === 'bank' && res.preview.account_id) setAccountId(res.preview.account_id);
      }
    } catch (e) {
      setPreview(null);
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const pickFile = (f) => {
    setFile(f); setMapping(null); setPreview(null); setClosing('');
    if (f) reread({ file: f, mapping: null, closing: '' });
  };
  const setColumn = (field, value) => {
    const next = { ...mapping, [field]: value || null };
    if (kind === 'bank' && field === 'amount' && value) { next.debit = null; next.credit = null; }
    if (kind === 'bank' && (field === 'debit' || field === 'credit') && value) next.amount = null;
    setMapping(next);
    reread({ mapping: next });
  };

  const use = async () => {
    setBusy(true); setError(null);
    try {
      const res = await send(true);
      onSaved(res);
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };

  const s = preview?.summary;
  const needsBalance = preview?.needs?.includes('closing_balance');

  return (
    <div className="fixed inset-0 z-50 flex items-start md:items-center justify-center bg-slate-900/40 p-3 md:p-6 overflow-y-auto"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="upload-h"
        className="w-full max-w-3xl bg-white rounded-2xl shadow-xl border border-slate-200 my-6">
        <div className="px-5 md:px-6 py-4 border-b border-slate-200 flex items-start justify-between gap-4">
          <div>
            <h2 id="upload-h" className="text-lg font-semibold text-slate-900">
              {k.upload} · {isLedger ? ledger.name : monthLabel(period.month)}
            </h2>
            <p className="text-xs text-slate-600 mt-1 max-w-xl">{k.help}</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="text-slate-500 hover:text-slate-900 text-xl leading-none px-1">×</button>
        </div>

        <div className="px-5 md:px-6 py-5 space-y-5">
          <div className="flex flex-wrap items-center gap-3">
            <label className="text-sm font-semibold px-3.5 py-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 cursor-pointer focus-within:ring-2 focus-within:ring-blue-500">
              {file ? 'Choose another file' : 'Choose a file'}
              <input type="file" accept=".csv,.xlsx,.xls,.txt" className="sr-only"
                onChange={(e) => pickFile(e.target.files?.[0] || null)} />
            </label>
            <span className="text-sm text-slate-600 truncate max-w-[60%]">{file ? file.name : 'CSV or Excel, up to 25 MB'}</span>
            {k.template && (
              <button type="button" className="text-sm font-semibold text-blue-700 hover:text-blue-900 ml-auto"
                onClick={() => (k.template === 'budget'
                  ? apiDownload(API_ENDPOINTS.closeBudgetTemplate(period.id), undefined, `sidwell-budget-template-${period.month}.csv`)
                  : apiDownload(API_ENDPOINTS.closeLedgerTemplate(k.template), undefined, `sidwell-${k.template}-template.csv`)
                ).catch((e) => setError(e.message))}>
                Download a template
              </button>
            )}
          </div>
          {kind === 'trial_balance' && (
            <label className="text-xs text-slate-600 flex items-center gap-2">
              <span className="font-semibold">Trial balance at the end of</span>
              <input type="month" value={tbMonth} disabled={busy}
                onChange={(e) => { setTbMonth(e.target.value); if (file) reread({ tbMonth: e.target.value }); }}
                className="text-sm border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white text-slate-900" />
            </label>
          )}

          {busy && <p role="status" className="text-sm text-slate-500">Reading the file…</p>}
          {error && <p role="alert" className="text-sm rounded-lg px-3 py-2 bg-rose-50 border border-rose-200 text-rose-900">{error}</p>}

          {preview && (
            <>
              <section aria-labelledby="cols-h" className="space-y-2.5">
                <h3 id="cols-h" className="text-sm font-semibold text-slate-900">
                  Columns <span className="font-normal text-slate-500">· headers found on row {preview.header_row}</span>
                </h3>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                  {k.fields.map(([field, label]) => (
                    <label key={field} className="text-xs text-slate-600 space-y-1">
                      <span className="block font-semibold">{label}</span>
                      <select value={mapping?.[field] || ''} onChange={(e) => setColumn(field, e.target.value)} disabled={busy}
                        className="w-full text-sm border border-slate-300 rounded-lg px-2.5 py-2 bg-white text-slate-900">
                        <option value="">— none —</option>
                        {preview.columns.map((c) => <option key={c} value={c}>{c}</option>)}
                      </select>
                    </label>
                  ))}
                  {kind === 'gl_detail' && mapping?.amount && (
                    <label className="text-xs text-slate-600 space-y-1">
                      <span className="block font-semibold">Amount sign</span>
                      <select value={mapping?.amount_sign || ''} disabled={busy}
                        onChange={(e) => setColumn('amount_sign', e.target.value)}
                        className="w-full text-sm border border-slate-300 rounded-lg px-2.5 py-2 bg-white text-slate-900">
                        <option value="">Work it out (the reading that balances)</option>
                        <option value="debit">Debits positive, credits negative</option>
                        <option value="natural">Each account's own direction (QuickBooks GL)</option>
                      </select>
                    </label>
                  )}
                  {kind === 'bank' && (
                    <label className="text-xs text-slate-600 flex items-center gap-2 self-end pb-2">
                      <input type="checkbox" checked={!!mapping?.invert} disabled={busy}
                        onChange={(e) => { const next = { ...mapping, invert: e.target.checked }; setMapping(next); reread({ mapping: next }); }} />
                      Flip signs (the file shows money out as positive)
                    </label>
                  )}
                </div>
              </section>

              {kind === 'bank' && (
                <section className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <label className="text-xs text-slate-600 space-y-1">
                    <span className="block font-semibold">Ledger bank account</span>
                    <select value={accountId} disabled={busy} onChange={(e) => { setAccountId(e.target.value); reread({ accountId: e.target.value }); }}
                      className="w-full text-sm border border-slate-300 rounded-lg px-2.5 py-2 bg-white text-slate-900">
                      <option value="">— pick an account —</option>
                      {(preview.accounts || []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                    </select>
                  </label>
                  <label className="text-xs text-slate-600 space-y-1">
                    <span className="block font-semibold">
                      Statement closing balance {needsBalance ? '(required)' : '(optional: overrides the file)'}
                    </span>
                    <input value={closing} inputMode="decimal" placeholder={s?.closing_balance != null ? fmtExact(s.closing_balance) : 'e.g. 12,485.00'}
                      onChange={(e) => setClosing(e.target.value)} onBlur={() => reread({})} disabled={busy}
                      className={`w-full text-sm border rounded-lg px-2.5 py-2 ${needsBalance ? 'border-amber-400' : 'border-slate-300'}`} />
                  </label>
                </section>
              )}

              <Issues issues={preview.issues} />

              {s && kind === 'bank' && (
                <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3 border border-slate-200 rounded-xl p-4 bg-slate-50/60">
                  <Stat label="Transactions" value={`${s.lines} · ${s.first_date} to ${s.last_date}`} />
                  <Stat label="Money in" value={fmtExact(s.deposits)} />
                  <Stat label="Money out" value={fmtExact(s.withdrawals)} />
                  <Stat label="Opening → closing" value={s.closing_balance != null ? `${fmtExact(s.opening_balance)} → ${fmtExact(s.closing_balance)}` : null} />
                  {preview.book_balance != null && (
                    <p className="col-span-2 sm:col-span-4 text-xs text-slate-600">
                      The books say {fmtExact(preview.book_balance)} at month end. Differences are normal (uncleared items); the close explains them.
                    </p>
                  )}
                </dl>
              )}
              {preview.replaces_months?.length > 0 && (
                <p className="text-xs text-slate-600">Replaces what's on file for {preview.replaces_months.join(', ')}.</p>
              )}
              {s && kind === 'chart_of_accounts' && (
                <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3 border border-slate-200 rounded-xl p-4 bg-slate-50/60">
                  <Stat label="Accounts with a type" value={s.accounts} />
                  <Stat label="Bank accounts" value={s.bank_accounts.join(', ') || 'None found'} />
                  {s.tb_accounts_needing_type != null && (
                    <Stat label="Trial balance accounts typed" value={`${s.tb_accounts_typed} of ${s.tb_accounts_needing_type}`} />
                  )}
                  {preview.replaces_chart && <p className="col-span-2 sm:col-span-4 text-xs text-slate-600">Replaces the chart on file.</p>}
                </dl>
              )}
              {s && kind === 'trial_balance' && (
                <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3 border border-slate-200 rounded-xl p-4 bg-slate-50/60">
                  <Stat label="Accounts" value={s.accounts} />
                  <Stat label="P&L accounts" value={s.pnl_accounts} />
                  <Stat label="Debits minus credits" value={fmtExact(s.difference)} />
                  <Stat label="Bank accounts" value={s.bank_accounts.join(', ') || 'None found'} />
                </dl>
              )}
              {s && kind === 'gl_detail' && (
                <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3 border border-slate-200 rounded-xl p-4 bg-slate-50/60">
                  <Stat label="Posting lines" value={`${s.lines} · ${s.first_date} to ${s.last_date}`} />
                  <Stat label="Debits" value={fmtExact(s.debits)} />
                  <Stat label="Credits" value={fmtExact(s.credits)} />
                  <Stat label="Months" value={Object.entries(s.lines_by_month).map(([m, n]) => `${m} (${n})`).join(', ')} />
                </dl>
              )}
              {s && (kind === 'budget' || kind === 'signoff') && (
                <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3 border border-slate-200 rounded-xl p-4 bg-slate-50/60">
                  <Stat label="Accounts matched" value={`${s.matched_accounts} of ${s.ledger_accounts} P&L accounts`} />
                  {Object.entries(s.by_section).map(([section, total]) => <Stat key={section} label={section} value={fmtExact(total)} />)}
                </dl>
              )}

              {preview.sample?.length > 0 && (
                <div className="border border-slate-200 rounded-xl overflow-x-auto">
                  <table className="w-full text-sm min-w-[480px]">
                    <caption className="text-left text-[11px] uppercase tracking-wider text-slate-500 px-3 pt-2.5">
                      First {preview.sample.length} {{ bank: 'transactions as read', trial_balance: 'accounts as read', gl_detail: 'posting lines as read', chart_of_accounts: 'accounts as read' }[kind] || 'matched accounts'}
                    </caption>
                    <tbody>
                      {preview.sample.map((r, i) => (
                        <tr key={i} className="border-t border-slate-100 first:border-0">
                          {kind === 'bank' && (
                            <>
                              <td className="px-3 py-1.5 text-slate-500 whitespace-nowrap">{r.date}</td>
                              <td className="px-3 py-1.5 text-slate-800">{r.description}</td>
                            </>
                          )}
                          {(kind === 'budget' || kind === 'signoff') && (
                            <>
                              <td className="px-3 py-1.5 text-slate-800">{r.account_name}</td>
                              <td className="px-3 py-1.5 text-slate-500">{kind === 'signoff' ? (r.comment || '—') : r.section}</td>
                            </>
                          )}
                          {kind === 'trial_balance' && (
                            <>
                              <td className="px-3 py-1.5 text-slate-800">{r.number ? `${r.number} · ` : ''}{r.name}</td>
                              <td className="px-3 py-1.5 text-slate-500">{r.account_type || 'Unknown'}{SOURCE_LABEL[r.type_source] || ''}</td>
                            </>
                          )}
                          {kind === 'chart_of_accounts' && (
                            <>
                              <td className="px-3 py-1.5 text-slate-800">{r.number ? `${r.number} · ` : ''}{r.name}</td>
                              <td className="px-3 py-1.5 text-slate-500">{r.account_type}{r.raw_type && r.raw_type !== r.account_type ? ` (file says ${r.raw_type})` : ''}</td>
                            </>
                          )}
                          {kind === 'gl_detail' && (
                            <>
                              <td className="px-3 py-1.5 text-slate-500 whitespace-nowrap">{r.txn_date}</td>
                              <td className="px-3 py-1.5 text-slate-800">{r.account_id}{r.counterparty ? ` · ${r.counterparty}` : ''}</td>
                            </>
                          )}
                          {kind !== 'chart_of_accounts' && (
                            <td className="px-3 py-1.5 text-right tabular-nums font-semibold">
                              {fmtExact(kind === 'trial_balance' ? r.balance : kind === 'gl_detail' ? (r.debit - r.credit) : r.amount)}
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {preview.unmatched?.length > 0 && (
                <details className="text-sm">
                  <summary className="cursor-pointer font-semibold text-slate-700">
                    {preview.unmatched.length} row{preview.unmatched.length === 1 ? '' : 's'} not matched to a ledger account
                  </summary>
                  <ul className="mt-2 border border-slate-200 rounded-xl divide-y divide-slate-100">
                    {preview.unmatched.map((u) => (
                      <li key={u.row} className="px-3 py-1.5 flex justify-between gap-3">
                        <span>
                          <span className="text-slate-500 mr-2">Row {u.row}</span>{u.account}
                          <span className="block text-xs text-slate-500">
                            {u.reason === 'ambiguous'
                              ? `More than one ledger account has this name: ${(u.candidates || []).join(' or ')}`
                              : 'No ledger account with this name'}
                          </span>
                        </span>
                        <span className="tabular-nums">{fmtExact(u.amount)}</span>
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </>
          )}
        </div>

        <div className="px-5 md:px-6 py-4 border-t border-slate-200 flex flex-wrap items-center justify-end gap-2">
          <p className="text-xs text-slate-500 mr-auto">{k.footer}</p>
          <button type="button" onClick={onClose} className="text-sm font-semibold px-4 py-2.5 rounded-xl text-slate-700 hover:bg-slate-100">Cancel</button>
          <button type="button" onClick={use} disabled={!preview?.ok || busy}
            className="text-sm font-semibold px-4 py-2.5 rounded-xl bg-slate-900 text-white hover:bg-slate-700 disabled:bg-slate-300">
            Use this file
          </button>
        </div>
      </div>
    </div>
  );
}

function InputCard({ kind, input, editable, onUpload, onRemove }) {
  const k = KIND[kind];
  const optional = kind === 'signoff';
  const mine = input && !input.generated;
  const src = input?.source;
  return (
    <div className="border border-slate-200 rounded-2xl p-4 bg-white flex flex-col gap-2 min-w-0">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-slate-900">{k.title}</h3>
        {mine
          ? <Pill tone="bg-emerald-50 text-emerald-800">Your file</Pill>
          : optional
            ? <Pill tone="bg-slate-100 text-slate-600">Optional</Pill>
            : <Pill tone="bg-amber-50 text-amber-900">Demo (generated)</Pill>}
      </div>
      <p className="text-sm text-slate-700 truncate" title={input?.label}>
        {input ? input.label : optional
          ? "Already closed this month? Upload the numbers your team signed off to see them next to Sidwell's."
          : `A demo ${kind === 'bank' ? 'statement' : 'budget'} is generated when the close runs.`}
      </p>
      {mine && src && (
        <p className="text-xs text-slate-500">
          {src.uploaded_by ? `${src.uploaded_by} · ` : ''}{fmtWhen(src.uploaded_at)}
          {kind === 'bank' && input.closing_balance != null && ` · ${input.account_name}, closing ${fmtExact(input.closing_balance)}`}
          {(kind === 'budget' || kind === 'signoff') && input.unmatched?.length ? ` · ${input.unmatched.length} row${input.unmatched.length === 1 ? '' : 's'} unmatched` : ''}
        </p>
      )}
      {editable && (
        <div className="flex flex-wrap gap-2 mt-auto pt-1">
          <button type="button" onClick={onUpload}
            className="text-xs font-semibold px-3 py-2 rounded-lg border border-slate-300 text-slate-800 hover:bg-slate-900 hover:text-white hover:border-slate-900 transition-colors">
            {mine ? 'Replace file' : k.upload}
          </button>
          {mine && (
            <button type="button" onClick={onRemove} className="text-xs font-semibold px-3 py-2 rounded-lg text-slate-600 hover:bg-slate-100">
              {optional ? 'Remove' : 'Use demo instead'}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/**
 * The two inputs the ledger doesn't have, with who supplied each. Saving or
 * removing one calls `onChanged(state, { rerun })` so the workspace can re-run
 * the close with it.
 */
export default function InputsPanel({ state, editable, onChanged, onError }) {
  const [open, setOpen] = useState(null);
  const remove = async (kind) => {
    try {
      const next = await apiFetch(API_ENDPOINTS.closeInput(state.period.id, kind), { method: 'DELETE' });
      onChanged(next, { rerun: kind !== 'signoff' });
    } catch (e) {
      onError(e.message);
    }
  };
  return (
    <section aria-labelledby="inputs-h" className="space-y-2.5">
      <h2 id="inputs-h" className="text-sm font-semibold text-slate-900">
        Inputs <span className="font-normal text-slate-500">· the ledger comes from {state.period.data_source?.name || 'your ledger'}</span>
      </h2>
      <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
        {['bank', 'budget', 'signoff'].map((kind) => (
          <InputCard key={kind} kind={kind} input={state.inputs[kind]} editable={editable}
            onUpload={() => setOpen(kind)} onRemove={() => remove(kind)} />
        ))}
      </div>
      {open && (
        <UploadDialog kind={open} period={state.period} onClose={() => setOpen(null)}
          onSaved={(res) => { const kind = open; setOpen(null); onChanged(res.state, { rerun: kind !== 'signoff' }); }} />
      )}
    </section>
  );
}
