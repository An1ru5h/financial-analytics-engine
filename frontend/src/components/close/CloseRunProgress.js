import React from 'react';

/**
 * The five phases of a close, and what a run is doing right now.
 *
 * CLOSE_PHASES is the single source for both the "What Run close does"
 * explainer shown before a run and the live checklist shown during one. They
 * used to be separate lists of strings in CloseWorkspace.js, which is how a
 * promise and a reality drift apart. It is also the same order, and the same
 * keys, that CLOSE_PHASES in app/close/engine.py reports.
 *
 * The honesty rule, inherited from app/close/engine.py's CloseProgress and
 * app/engine/events.py: a phase is reported only once its work has happened,
 * and its summary carries only figures that work produced. A phase the run has
 * not reached is rendered as **not started** -- grey, no spinner, no tick, no
 * percentage. The engine cannot know in advance that a run will get there, and
 * a run that dies in Collect never does.
 */

export const CLOSE_PHASES = [
  ['collect', 'Collect', 'Reads the trial balance, P&L and every GL posting for the month, plus the bank statement and budget.'],
  ['match', 'Match', 'Matches each bank-account posting to a bank statement line.'],
  ['prove', 'Prove', 'Ties out the ledger: debits = credits, P&L = postings, mapped lines = net income, cash rolls forward.'],
  ['explain', 'Explain', 'Computes variances in code; AI explains the material ones from the actual postings, and is checked.'],
  ['approve', 'Approve', 'You clear exceptions and approve each line. Every action is logged.'],
].map(([key, name, what]) => ({ key, name, what }));

const n = (v) => (typeof v === 'number' ? v.toLocaleString() : v);

/** A short, factual summary of one finished phase. '' when there is nothing real to say. */
export function describePhase(key, detail) {
  if (!detail) return '';
  const bits = [];
  if (detail.error) return detail.error;

  if (key === 'match') {
    if (detail.nothing_to_match) return `Nothing to match: ${detail.nothing_to_match}.`;
    if (detail.bank_account) bits.push(detail.bank_account);
    if (typeof detail.matched === 'number') bits.push(`${n(detail.matched)} matched`);
    if (detail.unmatched_ledger) bits.push(`${n(detail.unmatched_ledger)} in the books only`);
    if (detail.unmatched_bank) bits.push(`${n(detail.unmatched_bank)} on the statement only`);
    if (detail.reconciled === false) bits.push('does not reconcile');
    else if (detail.reconciled === true) bits.push('reconciles');
  }
  if (key === 'prove') {
    if (typeof detail.checks === 'number') bits.push(`${n(detail.checks)} checks`);
    if (detail.passed) bits.push(`${n(detail.passed)} passed`);
    if (detail.failed) bits.push(`${n(detail.failed)} failed`);
    // Checks this ledger cannot fail prove nothing, so they are never counted
    // as passes.
    if (detail.not_proven) bits.push(`${n(detail.not_proven)} this source can't prove`);
  }
  if (key === 'explain') {
    if (typeof detail.variances === 'number') bits.push(`${n(detail.variances)} variances`);
    if (typeof detail.material === 'number') bits.push(`${n(detail.material)} material`);
    if (typeof detail.explained_by_model === 'number') bits.push(`${n(detail.explained_by_model)} explained by the model`);
  }
  if (key === 'approve') {
    if (detail.open_exceptions) {
      bits.push(`${n(detail.open_exceptions)} open exception${detail.open_exceptions === 1 ? '' : 's'}`);
    }
    if (detail.unapproved_material_variances) {
      bits.push(`${n(detail.unapproved_material_variances)} material line${detail.unapproved_material_variances === 1 ? '' : 's'} to approve`);
    }
    if (!bits.length) bits.push('nothing left to clear');
  }
  return bits.join(' · ');
}

const TONE = {
  done: 'text-emerald-700',
  awaiting_review: 'text-amber-700',
  failed: 'text-rose-700',
  running: 'text-slate-900',
};

function Mark({ status }) {
  if (status === 'done') {
    return (
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3.5"
        strokeLinecap="round" strokeLinejoin="round" className="text-emerald-500" aria-hidden="true">
        <polyline points="20 6 9 17 4 12" />
      </svg>
    );
  }
  if (status === 'failed') {
    return (
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3.5"
        strokeLinecap="round" strokeLinejoin="round" className="text-rose-500" aria-hidden="true">
        <line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" />
      </svg>
    );
  }
  if (status === 'awaiting_review') {
    return <span className="block w-[10px] h-[10px] rounded-full bg-amber-400" aria-hidden="true" />;
  }
  if (status === 'running') {
    return <span className="block w-[10px] h-[10px] rounded-full border-2 border-slate-300 border-t-slate-600 animate-spin" aria-hidden="true" />;
  }
  // Not started. An empty ring, which is what "we have not got there" looks
  // like -- never a tick and never a spinner.
  return <span className="block w-[10px] h-[10px] rounded-full border-2 border-slate-200" aria-hidden="true" />;
}

const STATUS_WORD = {
  done: 'done',
  running: 'running',
  failed: 'failed',
  awaiting_review: 'waiting for you',
};

/**
 * The live checklist. `progress` is the run's `progress` array exactly as the
 * API returned it; phases missing from it have not been reached.
 */
export default function CloseRunProgress({ progress, status, error }) {
  const reported = new Map((progress || []).map((p) => [p.phase, p]));
  const collect = reported.get('collect');
  const steps = (collect && collect.detail && collect.detail.steps) || [];

  return (
    <div role="status" aria-live="polite"
      className="px-4 py-4 rounded-2xl border border-blue-200 bg-blue-50/60">
      <div className="flex items-baseline justify-between gap-3">
        <p className="text-sm font-semibold text-slate-900">
          {status === 'running' && !progress?.length ? 'Queued — waiting for a free worker.' : 'Running the close.'}
        </p>
        {status === 'abandoned' && (
          <span className="text-xs font-semibold text-rose-700">
            This run stopped reporting. The server may have restarted.
          </span>
        )}
      </div>
      {error && <p className="mt-1 text-xs text-rose-800">{error}</p>}

      <ol aria-label="Close progress" className="mt-3 space-y-1.5">
        {CLOSE_PHASES.map(({ key, name }) => {
          const row = reported.get(key);
          const phaseStatus = row ? row.status : 'not_started';
          const summary = row && row.status !== 'running' ? describePhase(key, row.detail) : '';
          return (
            <li key={key} className="text-xs">
              <div className="flex items-start gap-2">
                <span className="shrink-0 mt-[3px]"><Mark status={phaseStatus} /></span>
                <span className="min-w-0">
                  <span className={`font-medium ${TONE[phaseStatus] || 'text-slate-400'}`}>{name}</span>
                  {!row && <span className="text-slate-400"> — not started</span>}
                  {row && row.status === 'running' && <span className="text-slate-500"> — running</span>}
                  {summary && <span className="text-slate-500"> — {summary}</span>}
                  {row && STATUS_WORD[row.status] && (
                    <span className="sr-only"> ({STATUS_WORD[row.status]})</span>
                  )}
                </span>
              </div>

              {/* The eight ledger reads, each with the row count it returned.
                  "Read 1,284 GL postings" is worth more than any spinner. */}
              {key === 'collect' && steps.length > 0 && (
                <ul className="mt-1 ml-5 space-y-0.5">
                  {steps.map((s) => (
                    <li key={s.key} className="text-[11px] text-slate-500">
                      {s.label}
                      {typeof s.rows === 'number' && (
                        <span className="text-slate-400"> — {n(s.rows)} row{s.rows === 1 ? '' : 's'}</span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
