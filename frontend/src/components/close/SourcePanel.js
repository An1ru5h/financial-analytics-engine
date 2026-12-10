import React, { useEffect } from 'react';
import { fmtExact } from './format';

const KIND_LABEL = {
  number: 'Computed in code',
  ai: 'Written by AI, checked against the facts',
  code: 'Written by code',
  human: 'Written by a person',
  check: 'Tie-out check',
  exception: 'Exception',
  match: 'Bank match',
  tieout: 'Tie-out figure',
  flag: 'Exception rule',
  driver: 'Variance driver',
};

/**
 * Side panel showing exactly what one cell was based on: the snapshot,
 * mapping, check or rule behind it, and the ledger postings it came from
 * (cited ones marked).
 */
export default function SourcePanel({ source, onClose }) {
  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  if (!source) return null;
  const cited = new Set(source.cited || []);

  return (
    <aside
      aria-label="Source"
      className="fixed inset-0 z-40 bg-white flex flex-col md:static md:z-auto md:w-[420px] md:shrink-0 md:border-l md:border-slate-200"
    >
      <div className="px-5 py-4 border-b border-slate-100 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">{KIND_LABEL[source.kind] || 'Source'}</p>
          <h2 className="text-sm font-semibold text-slate-900 mt-1">{source.title}</h2>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close source panel"
          className="p-2 -mr-2 text-slate-500 hover:text-slate-900 hover:bg-slate-100 rounded-lg transition-colors"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M18 6 6 18M6 6l12 12" />
          </svg>
        </button>
      </div>

      <div className="flex-1 overflow-y-auto px-5 py-5 space-y-6">
        {source.value != null && (
          <p className="text-2xl font-bold text-slate-900 tabular-nums">{fmtExact(source.value)}</p>
        )}
        {source.text && (
          <blockquote className="text-sm text-slate-800 leading-relaxed border border-slate-200 rounded-xl p-3.5 bg-slate-50">
            {source.text}
            {source.author && <footer className="text-xs text-slate-500 mt-2">— {source.author}</footer>}
          </blockquote>
        )}
        {source.note && (
          <p className="text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded-xl px-3.5 py-2.5 leading-relaxed">{source.note}</p>
        )}

        {source.basis?.length > 0 && (
          <section>
            <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-2">Based on</h3>
            <ul className="space-y-2">
              {source.basis.map((b, i) => (
                <li key={i} className="text-sm text-slate-700 leading-snug flex gap-2">
                  <span className="mt-1.5 w-1.5 h-1.5 rounded-full bg-slate-400 shrink-0" aria-hidden="true"></span>
                  <span>{b}</span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {source.refs?.length > 0 && (
          <section>
            <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-2">Sources</h3>
            <dl className="divide-y divide-slate-100 border border-slate-200 rounded-xl">
              {source.refs.filter((r) => r.detail != null && r.detail !== '').map((r) => (
                <div key={r.label} className="px-3.5 py-2.5 flex flex-col gap-0.5">
                  <dt className="text-[11px] font-semibold text-slate-500">{r.label}</dt>
                  <dd className="text-sm text-slate-800 break-words">{r.detail}</dd>
                </div>
              ))}
            </dl>
          </section>
        )}

        {source.postings?.length > 0 && (
          <section>
            <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-2">
              Ledger postings{source.postingsTotal > source.postings.length ? ` (largest ${source.postings.length} of ${source.postingsTotal})` : ''}
            </h3>
            <ul className="border border-slate-200 rounded-xl divide-y divide-slate-100">
              {source.postings.map((p, i) => (
                <li key={`${p.txn_id}-${i}`} className={`px-3.5 py-2.5 text-sm ${cited.has(p.txn_id) ? 'bg-blue-50' : ''}`}>
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="font-medium text-slate-900 truncate">{p.counterparty || p.memo || p.type || 'Posting'}</span>
                    <span className="tabular-nums text-slate-900 shrink-0">{fmtExact(p.amount)}</span>
                  </div>
                  <div className="text-xs text-slate-500 mt-0.5 flex flex-wrap gap-x-2">
                    <span>{p.date}</span>
                    <span>{p.type}</span>
                    {p.txn_id && <span>Txn {p.txn_id}</span>}
                    {cited.has(p.txn_id) && <span className="font-semibold text-blue-800">Cited</span>}
                  </div>
                </li>
              ))}
            </ul>
          </section>
        )}

        {source.sql && (
          <section>
            <h3 className="text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-2">Rule</h3>
            <pre className="text-xs bg-slate-900 text-slate-100 rounded-xl p-3.5 overflow-x-auto whitespace-pre-wrap">{source.sql}</pre>
          </section>
        )}

        {source.kind === 'ai' && (
          <p className="text-xs text-slate-500 leading-relaxed">
            Sidwell checked that every amount and transaction in this sentence appears in the facts above. It never changes the numbers.
          </p>
        )}
      </div>
    </aside>
  );
}
