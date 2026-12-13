import React, { useCallback, useEffect, useState } from 'react';
import { apiFetch, apiUpload, API_ENDPOINTS } from '../../config/api';
import SourcePanel from '../close/SourcePanel';
import { ContextStep, ScrubStep, UploadStep } from './PrepareSteps';
import { ExceptionsStep, ExplainStep, TieOutStep } from './ResultSteps';
import { AuditStep, SummaryStep } from './ReviewSteps';
import { Button, duration, NamesContext } from './ui';
import useMasking from './masking/useMasking';
import PageHeader from '../PageHeader';

const STORAGE_KEY = 'sidwell.sandbox.session';
const STEPS = ['Upload', 'Scrub', 'Context', 'Tie-out', 'Exceptions', 'Explanations', 'Audit log', 'Summary'];
const RUN_TIMEOUT_MS = 180000;

function stepAllowed(i, s) {
  if (i === 0) return true;
  if (!s) return false;
  if (i === 1) return s.source === 'sample' ? Boolean(s.files.gl && s.files.reported) : Boolean(s.files.gl);
  if (i === 2) return Boolean(s.scrubbed && s.files.reported);
  return Boolean(s.results);
}

function SafetyPanel({ session, payloadInfo, names }) {
  const aiOn = session?.ai_enabled;
  const live = aiOn && session.source !== 'sample';
  const own = session && session.source !== 'sample';
  return (
    <div className="mb-4 rounded-lg border border-emerald-200 bg-emerald-50/60 px-3 py-2 text-[11px] text-emerald-950 leading-relaxed">
      <span className="font-semibold">Sandbox:</span> read-only · in-memory session on Sidwell’s server · deleted when you end
      the session or after 2 h idle · never used for model training ·{' '}
      {own && (session.masked_in === 'server'
        ? <>ledger pulled by Sidwell’s server and masked there immediately; other files masked on your computer · </>
        : <>names replaced on your computer before upload; Sidwell’s server never receives them · </>)}
      {live ? (
        <span className="font-semibold text-amber-900">
          AI wording is on: scrubbed facts for material variances ({payloadInfo ? payloadInfo.fields.join(', ') : 'see “What would be sent”'})
          are sent to {payloadInfo ? `${payloadInfo.provider} (${payloadInfo.host})` : 'the configured AI provider'}.
        </span>
      ) : aiOn ? (
        <span>AI wording was prepared in advance from scrubbed facts; nothing is sent beyond Sidwell’s server.</span>
      ) : (
        <span className="font-semibold">nothing is sent beyond Sidwell’s server.</span>
      )}
      {own && session.scrubbed && (
        <span className="block mt-1">
          {names.has ? (
            <label className="inline-flex items-center gap-1.5 font-semibold cursor-pointer">
              <input type="checkbox" checked={names.show} onChange={(e) => names.setShow(e.target.checked)} />
              Show real names (this computer only)
            </label>
          ) : (
            <span>Showing tokens: the real names exist only in the browser tab that masked the files.</span>
          )}
        </span>
      )}
    </div>
  );
}

function AiDialog({ payload, enabling, isSample, busy, onConfirm, onClose }) {
  return (
    <div className="fixed inset-0 z-50 bg-slate-900/40 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label="What would be sent to the AI">
      <div className="bg-white rounded-2xl max-w-3xl w-full max-h-[85vh] flex flex-col">
        <div className="px-5 py-4 border-b border-slate-100">
          <h2 className="text-base font-bold text-slate-900">
            {isSample ? 'The facts the prepared AI wording was written from' : 'Exactly what would be sent to the AI'}
          </h2>
          <p className="text-sm text-slate-600 mt-1">
            {isSample
              ? 'For the sample company this wording was prepared in advance; nothing is sent during your session.'
              : <>Provider <b>{payload.provider}</b>, model <b>{payload.model}</b>, host <b>{payload.host}</b>. One request per material variance, containing only these scrubbed fields. No raw rows, no file contents.</>}
          </p>
          <p className="text-xs text-slate-500 mt-2">Fields: {payload.fields.join(', ')}</p>
        </div>
        <pre className="flex-1 overflow-auto text-[11px] bg-slate-950 text-slate-100 p-4 m-0 whitespace-pre-wrap">{JSON.stringify(payload.items, null, 2)}</pre>
        <div className="px-5 py-3 border-t border-slate-100 flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>{enabling ? 'Cancel' : 'Close'}</Button>
          {enabling && <Button onClick={onConfirm} disabled={busy}>{isSample ? 'Turn on' : 'Turn on and send these'}</Button>}
        </div>
      </div>
    </div>
  );
}

const MULTI = ['gl', 'bank'];
const ORDER = ['gl', 'bank', 'budget', 'reported'];

/** Real names back in for the source panel's display only. */
function nameSource(src, n) {
  if (!src) return src;
  return {
    ...src, title: n(src.title), text: n(src.text), note: n(src.note), basis: src.basis && src.basis.map(n),
    postings: (src.postings || []).map((p) => ({ ...p, counterparty: n(p.counterparty), memo: n(p.memo) })),
  };
}

export default function SandboxFlow({ canUseOwnFiles = false, onRequestSignIn, onOpenConnectors }) {
  const masking = useMasking();
  const [pending, setPending] = useState({});
  const [masked, setMasked] = useState(null);
  const [showNames, setShowNames] = useState(true);
  const [ledgers, setLedgers] = useState(null);
  const [session, setSession] = useState(null);
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [fileErrors, setFileErrors] = useState({});
  const [expired, setExpired] = useState(false);
  const [source, setSource] = useState(null);
  const [aiDialog, setAiDialog] = useState(null);
  const [payloadInfo, setPayloadInfo] = useState(null);
  const [now, setNow] = useState(Date.now());

  const fail = useCallback((e) => {
    if (e && e.status === 410) {
      setExpired(true);
      setSession(null);
      setStep(0);
      sessionStorage.removeItem(STORAGE_KEY);
      return;
    }
    setError(e?.message || 'Something went wrong.');
  }, []);

  const call = useCallback(async (fn) => {
    setBusy(true);
    setError(null);
    try {
      const st = await fn();
      if (st && st.id) {
        setSession({ ...st, syncedAt: Date.now() });
        sessionStorage.setItem(STORAGE_KEY, st.id);
      }
      return st;
    } catch (e) {
      fail(e);
      return null;
    } finally {
      setBusy(false);
    }
  }, [fail]);

  useEffect(() => {
    const sid = sessionStorage.getItem(STORAGE_KEY);
    if (!sid) return;
    call(() => apiFetch(API_ENDPOINTS.sandboxSession(sid))).then((st) => {
      if (!st) return;
      setStep(st.results ? 3 : stepAllowed(2, st) ? 2 : st.source === 'sample' && stepAllowed(1, st) ? 1 : 0);
    });
  }, [call]);

  useEffect(() => {
    if (!session) return undefined;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [session]);

  useEffect(() => {
    if (session?.ai_enabled && session.source !== 'sample' && session.results) {
      apiFetch(API_ENDPOINTS.sandboxAiPayload(session.id)).then(setPayloadInfo).catch(() => setPayloadInfo(null));
    } else {
      setPayloadInfo(null);
    }
  }, [session?.id, session?.ai_enabled, session?.source, session?.results]); // eslint-disable-line react-hooks/exhaustive-deps

  const id = session?.id;
  useEffect(() => { setFileErrors({}); setPending({}); setMasked(null); }, [id]);
  useEffect(() => {
    if (!canUseOwnFiles || session) return;
    apiFetch(API_ENDPOINTS.sandboxLedgers).then(setLedgers).catch(() => setLedgers([]));
  }, [canUseOwnFiles, session]);
  const allowedStep = (i) => stepAllowed(i, session) || (i === 1 && Boolean(masked));
  const go = (i) => { if (allowedStep(i)) { setStep(i); window.scrollTo({ top: 0, behavior: 'smooth' }); } };

  const startSample = () => call(() => apiFetch(API_ENDPOINTS.sandboxSessions, { method: 'POST', body: { source: 'sample' }, timeoutMs: 60000 }))
    .then((st) => { if (st) { setExpired(false); setStep(0); } });
  const startUpload = (quarter) => call(() => apiFetch(API_ENDPOINTS.sandboxSessions, { method: 'POST', body: { source: 'upload', quarter } }))
    .then((st) => { if (st) { setExpired(false); masking.reset(); } });
  // The server masks a pulled ledger as it reads it and sends the name list
  // back once, in this response; it's kept in this tab's memory only.
  const startLedger = async (dataSourceId, quarter) => {
    masking.reset();
    const st = await call(() => apiFetch(API_ENDPOINTS.sandboxFromLedger, {
      method: 'POST', body: { data_source_id: dataSourceId, quarter }, timeoutMs: RUN_TIMEOUT_MS,
    }));
    if (st) {
      masking.adopt(st.names);
      setExpired(false);
    }
  };

  // Files stay in the browser until they've been masked and checked.
  const pick = (kind, file, add) => {
    setMasked(null);
    setFileErrors((prev) => ({ ...prev, [kind]: null }));
    setPending((prev) => ({ ...prev, [kind]: add ? [...(prev[kind] || []), { file, add: Boolean(session?.files?.[kind]) || (prev[kind] || []).length > 0 }] : [{ file, add: false }] }));
  };
  const removePending = (kind, i) => {
    setMasked(null);
    setPending((prev) => ({ ...prev, [kind]: (prev[kind] || []).filter((_, j) => j !== i) }));
  };
  const jobFiles = () => ORDER.flatMap((kind) => (pending[kind] || []).map((p, i) => ({ key: `${kind}:${i}`, kind, file: p.file })));

  // Masking happens in a Web Worker on this computer. If it fails, nothing is
  // uploaded: there is no fallback to masking on the server.
  const runMask = async (sensitive = {}) => {
    setBusy(true);
    setError(null);
    try {
      const res = await masking.mask(jobFiles(), sensitive);
      const errs = {};
      res.errors.forEach((e) => { errs[e.key.split(':')[0]] = { filename: e.filename, message: e.message }; });
      setFileErrors(errs);
      setMasked({ ...res, sensitive });
      return res;
    } catch (e) {
      setMasked(null);
      setError(e?.message || 'Masking failed in this browser. Nothing was uploaded.');
      return null;
    } finally {
      setBusy(false);
    }
  };
  const maskPending = async () => {
    const res = await runMask({});
    if (!res) return;
    if (res.errors.length && !res.results.length) return; // errors are shown on the file cards
    setStep(1);
    window.scrollTo({ top: 0 });
  };

  // Uploads only the masked CSVs. The name list is kept here, never sent.
  const uploadMasked = async () => {
    if (!masked || masked.errors.length) return;
    setBusy(true);
    setError(null);
    masking.commit(masked.mapping);
    let st = null;
    const seen = {};
    try {
      for (const r of masked.results) {
        const [kind, idx] = r.key.split(':');
        const entry = pending[kind][Number(idx)];
        const append = MULTI.includes(kind) && (seen[kind] || entry.add);
        seen[kind] = true;
        const fd = new FormData();
        fd.append('file', new Blob([r.csv], { type: 'text/csv' }), r.name);
        fd.append('premasked', 'true');
        fd.append('original_sha256', r.originalSha256);
        fd.append('mask_counts', JSON.stringify({ ...r.counts, sensitive_columns: masked.sensitive[r.key] || [] }));
        fd.append('append', append ? 'true' : 'false');
        try {
          st = await apiUpload(API_ENDPOINTS.sandboxFile(id, kind), fd);
        } catch (e) {
          if (e && e.status === 410) { fail(e); return; }
          setFileErrors((prev) => ({ ...prev, [kind]: { filename: r.filename, message: e?.message || 'Something went wrong.' } }));
          setMasked(null);
          setStep(0);
          return;
        }
        if (st && st.id) setSession({ ...st, syncedAt: Date.now() });
        setPending((prev) => ({ ...prev, [kind]: (prev[kind] || []).map((p, j) => (j === Number(idx) ? null : p)) }));
      }
      setPending({});
      setMasked(null);
      setStep(st && st.scrubbed && st.files.reported ? 2 : 0);
      window.scrollTo({ top: 0 });
    } finally {
      setBusy(false);
      setPending((prev) => Object.fromEntries(Object.entries(prev).map(([k, l]) => [k, l.filter(Boolean)])));
    }
  };
  const applyScrub = (sensitive) => call(() => apiFetch(API_ENDPOINTS.sandboxScrub(id), { method: 'POST', body: { sensitive } }))
    .then((st) => { if (st) { setStep(2); window.scrollTo({ top: 0 }); } });
  const saveContext = async (answers) => {
    const st = await call(() => apiFetch(API_ENDPOINTS.sandboxContext(id), { method: 'PUT', body: { answers }, timeoutMs: RUN_TIMEOUT_MS }));
    if (!st) return;
    const ran = st.results ? st : await call(() => apiFetch(API_ENDPOINTS.sandboxRun(id), { method: 'POST', timeoutMs: RUN_TIMEOUT_MS }));
    if (ran) { setStep(3); window.scrollTo({ top: 0 }); }
  };
  // "Edit this rule" on a flag: open the audit step at that rule's editor.
  const editRule = (ruleId) => {
    setStep(6);
    setTimeout(() => {
      const el = document.getElementById(`rule-${ruleId}`);
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, 50);
  };
  const saveRule = (ruleId, params) => call(() => apiFetch(API_ENDPOINTS.sandboxRule(id, ruleId), { method: 'PATCH', body: { params }, timeoutMs: RUN_TIMEOUT_MS }));
  const signOff = (key, note) => call(() => apiFetch(API_ENDPOINTS.sandboxSignoff(id), { method: 'POST', body: { key, note } }));
  // What the reviewer did about a flag or a figure that doesn't match. The note is
  // masked here first, so a real name typed into it never reaches the server.
  const setAction = (kind, itemId, status, note) => call(async () => {
    const masked = await masking.maskNote(note);
    return apiFetch(API_ENDPOINTS.sandboxActions(id), { method: 'POST', body: { kind, id: itemId, status, note: masked } });
  });
  const setAi = (enabled) => call(() => apiFetch(API_ENDPOINTS.sandboxAi(id), { method: 'PATCH', body: { enabled }, timeoutMs: RUN_TIMEOUT_MS }))
    .then(() => setAiDialog(null));
  const previewAi = async (enabling) => {
    try {
      const payload = await apiFetch(API_ENDPOINTS.sandboxAiPayload(id));
      setAiDialog({ payload, enabling });
    } catch (e) { fail(e); }
  };
  // Turning AI on always shows the payload first; turning it off needs no preview.
  const toggleAi = () => (session.ai_enabled ? setAi(false) : previewAi(true));
  const exportPdf = async () => {
    await call(() => apiFetch(API_ENDPOINTS.sandboxExport(id), { method: 'POST' }));
    setTimeout(() => window.print(), 50);
  };
  const endSession = async () => {
    try { await apiFetch(API_ENDPOINTS.sandboxSession(id), { method: 'DELETE' }); } catch (e) { /* already gone */ }
    sessionStorage.removeItem(STORAGE_KEY);
    masking.reset();
    setSession(null);
    setStep(0);
    setSource(null);
  };

  const openSource = async (spec) => {
    setSource({ ...spec, postings: [] });
    try {
      const t = await apiFetch(API_ENDPOINTS.sandboxTransactions(id), {
        method: 'POST', body: { txn_ids: spec.txn_ids || [], bank_ids: spec.bank_ids || [] },
      });
      const byTxn = new Map();
      t.lines.forEach((l) => {
        const cur = byTxn.get(l.txn_id);
        if (!cur || Math.abs(l.amount) > Math.abs(cur.amount)) {
          byTxn.set(l.txn_id, { txn_id: l.txn_id, date: l.date, type: `${l.txn_type || 'Posting'} · ${l.doc || ''}`.trim(), counterparty: l.counterparty || l.memo, memo: l.memo, amount: l.amount });
        }
      });
      const postings = [...t.bank.map((b) => ({ txn_id: b.id, date: b.date, type: `Bank line · ${b.entity}`, counterparty: b.description, amount: b.amount })), ...byTxn.values()]
        .sort((a, b) => (a.date < b.date ? -1 : 1));
      setSource((cur) => (cur && cur.title === spec.title ? {
        ...cur, postings, postingsTotal: postings.length,
        cited: [...(spec.cited || []), ...(spec.bank_ids || [])],
        refs: [{ label: 'Transactions', detail: `${postings.length}${t.truncated ? '+' : ''}` }],
      } : cur));
    } catch (e) { fail(e); }
  };

  // Counted from the server's figure, so a skewed browser clock can't distort it.
  const elapsed = session ? session.elapsed_seconds + Math.floor((now - session.syncedAt) / 1000) : 0;

  const names = { has: masking.hasMapping, show: showNames, setShow: setShowNames };
  const n = masking.hasMapping && showNames ? masking.unmask : (t) => t;

  return (
    <NamesContext.Provider value={n}>
    <div className="sandbox-root flex h-full min-h-0">
      <div className="flex-1 min-w-0 flex flex-col min-h-0">
        <PageHeader
          className="no-print"
          title="Quarter review"
          subtitle="Reproduce a past quarter’s reported numbers, find what didn’t match, and explain why."
          actions={session && (
            <>
              <span className="text-xs text-slate-500 tabular-nums" title="Time since this session started">⏱ {duration(elapsed)}</span>
              <Button variant="secondary" className="!py-1.5 !px-3 !text-xs" onClick={endSession}>End session</Button>
            </>
          )}
        >
          <nav aria-label="Steps" className="mt-2">
            <ol className="flex flex-wrap gap-1">
              {STEPS.map((label, i) => {
                const allowed = allowedStep(i);
                const current = i === step;
                const done = allowed && i < step;
                return (
                  <li key={label}>
                    <button type="button" onClick={() => go(i)} disabled={!allowed}
                      aria-current={current ? 'step' : undefined}
                      title={label}
                      className={`flex items-center gap-1.5 pl-1 pr-2.5 py-1 rounded-full text-xs font-medium transition-colors ${current ? 'bg-slate-900 text-white' : allowed ? 'text-slate-700 hover:bg-slate-100' : 'text-slate-300 cursor-not-allowed'}`}>
                      <span className={`w-[18px] h-[18px] rounded-full text-[10px] flex items-center justify-center ${current ? 'bg-white text-slate-900' : done ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-100 text-slate-500'}`}>{done ? '✓' : i + 1}</span>
                      <span className={current ? '' : 'hidden lg:inline'}>{label}</span>
                    </button>
                  </li>
                );
              })}
            </ol>
          </nav>
        </PageHeader>
      <div className="flex-1 min-w-0 overflow-y-auto">
        <div className="max-w-6xl mx-auto px-4 md:px-6 py-4">
          <div className="no-print">
            <SafetyPanel session={session} payloadInfo={payloadInfo} names={names} />

            {expired && (
              <div className="mb-5 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-950 flex flex-wrap items-center justify-between gap-3">
                <span>Session expired. Your data was deleted. Reload the sample company or upload again.</span>
                <Button onClick={startSample} disabled={busy}>Reload sample company</Button>
              </div>
            )}
            {error && (
              <div role="alert" className="mb-5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900 flex justify-between gap-3">
                <span>{error}</span>
                <button type="button" className="font-semibold" onClick={() => setError(null)}>Dismiss</button>
              </div>
            )}
            {busy && <p className="mb-3 text-sm text-slate-500" aria-live="polite">Working…</p>}
          </div>

          {step === 0 && (
            <UploadStep session={session} busy={busy} canUseOwnFiles={canUseOwnFiles} onRequestSignIn={onRequestSignIn}
              fileErrors={fileErrors} pending={pending} ledgers={ledgers} onOpenConnectors={onOpenConnectors}
              onStartSample={startSample} onStartUpload={startUpload} onStartLedger={startLedger}
              onPick={pick} onRemovePending={removePending} onMask={maskPending}
              onNext={() => go(session && session.source !== 'sample' ? 2 : 1)} />
          )}
          {step === 1 && session && (
            <ScrubStep session={session} masked={masked} busy={busy} hasMapping={masking.hasMapping}
              onApply={applyScrub} onNext={() => go(2)} onError={fail}
              onRemask={runMask} onUploadMasked={uploadMasked} onBack={() => setStep(0)} />
          )}
          {step === 2 && session && <ContextStep session={session} busy={busy} onSave={saveContext} />}
          {step === 3 && session?.results && <TieOutStep session={session} busy={busy} onOpenSource={openSource} onSetAction={setAction} onNext={() => go(4)} />}
          {step === 4 && session?.results && <ExceptionsStep session={session} busy={busy} onOpenSource={openSource} onEditRule={editRule} onSetAction={setAction} onNext={() => go(5)} />}
          {step === 5 && session?.results && (
            <ExplainStep session={session} busy={busy} onOpenSource={openSource} onSignOff={signOff}
              onAiPreview={() => previewAi(false)} onAiToggle={toggleAi} onNext={() => go(6)} />
          )}
          {step === 6 && session?.results && <AuditStep session={session} busy={busy} hasMapping={masking.hasMapping} onSaveRule={saveRule} onNext={() => go(7)} />}
          {step === 7 && session?.results && <SummaryStep session={session} busy={busy} hasMapping={masking.hasMapping} payloadInfo={payloadInfo} onExport={exportPdf} onEnd={endSession} />}
        </div>
      </div>
      </div>
      {source && <div className="no-print contents"><SourcePanel source={nameSource(source, n)} onClose={() => setSource(null)} /></div>}
      {aiDialog && (
        <AiDialog payload={aiDialog.payload} enabling={aiDialog.enabling} isSample={session?.source === 'sample'} busy={busy}
          onConfirm={() => setAi(true)} onClose={() => setAiDialog(null)} />
      )}
    </div>
    </NamesContext.Provider>
  );
}
