import React from 'react';

/**
 * What the engine is actually doing, while it does it.
 *
 * Driven entirely by the stage events the backend emits. The rule it inherits
 * from app/engine/events.py: a stage is emitted only from the line that
 * finished the work, and its detail carries only values that work already
 * computed.
 *
 * So this component renders what it was told and nothing else. There is no
 * list of expected steps, no greyed-out "pending" row for a stage that has
 * not been reported, and no progress percentage -- because the engine cannot
 * honestly know in advance which steps a question will need. A journal-entry
 * question is claimed by the first answerer and never touches the query
 * planner at all; showing it a greyed-out "Running the query" row would be
 * inventing a step that was never going to run.
 *
 * The figures it shows -- rows sampled, rows returned, milliseconds -- are the
 * real ones, lifted from the audit metadata the query already produced.
 */

const LABELS = {
  routing: 'Reading the question',
  resolving: 'Finding the data',
  profiling: 'Profiling the source',
  planning: 'Planning the query',
  querying: 'Running the query',
  fallback: 'Trying another route',
  explaining: 'Writing the explanation',
};

const n = (value) => (typeof value === 'number' ? value.toLocaleString() : value);

/** A short, factual summary of one finished stage. Empty when there is nothing real to say. */
function describe(key, detail) {
  if (!detail) return '';
  const bits = [];

  if (key === 'routing' && detail.answered_by) {
    if (detail.answered_by !== 'dataset_engine') bits.push(`answered by ${detail.answered_by.replace(/_/g, ' ')}`);
  }
  if (key === 'resolving') {
    if (detail.dataset) bits.push(detail.dataset);
    if (detail.source && detail.source !== detail.dataset) bits.push(detail.source);
  }
  if (key === 'profiling') {
    if (detail.profiled === false) bits.push('source could not be read');
    else if (typeof detail.rows_sampled === 'number') bits.push(`sampled ${n(detail.rows_sampled)} rows`);
  }
  if (key === 'planning') {
    if (detail.analysis) bits.push(detail.analysis);
    // Said plainly: the model did not understand the question and a keyword
    // guess was used. This used to be buried in a parenthetical in the prose.
    if (detail.used_fallback) bits.push('keyword fallback, not the model');
  }
  if (key === 'querying') {
    if (detail.ran === false) bits.push('nothing was run');
    else {
      if (typeof detail.summary_rows_returned === 'number') bits.push(`${n(detail.summary_rows_returned)} rows`);
      if (detail.execution_mode) bits.push(detail.execution_mode);
    }
  }
  if (key === 'fallback') {
    bits.push(detail.answered_by ? `answered by ${detail.answered_by.replace(/_/g, ' ')}` : 'no route worked');
  }
  if (key === 'explaining' && typeof detail.chars === 'number') {
    bits.push(`${n(detail.chars)} characters`);
  }
  return bits.join(' · ');
}

function PipelineStages({ stages, isMobile = false }) {
  if (!stages || stages.length === 0) return null;

  // Collapse the started/done pair for each stage into one row, keeping the
  // order in which each stage first appeared.
  const order = [];
  const byKey = new Map();
  for (const event of stages) {
    if (!byKey.has(event.key)) {
      order.push(event.key);
      byKey.set(event.key, { key: event.key, done: false, detail: null, ms: null });
    }
    const row = byKey.get(event.key);
    if (event.status === 'done') {
      row.done = true;
      row.detail = event.detail || null;
      row.ms = typeof event.ms === 'number' ? event.ms : null;
    }
  }

  return (
    <ol
      aria-label="Analysis progress"
      className={`mb-4 space-y-1.5 ${isMobile ? 'text-[11px]' : 'text-xs'}`}
    >
      {order.map((key) => {
        const row = byKey.get(key);
        const summary = row.done ? describe(key, row.detail) : '';
        return (
          <li key={key} className="flex items-start gap-2 text-slate-500">
            <span className="shrink-0 mt-[3px]" aria-hidden="true">
              {row.done ? (
                <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round" className="text-emerald-500"><polyline points="20 6 9 17 4 12" /></svg>
              ) : (
                <span className="block w-[9px] h-[9px] rounded-full border-2 border-slate-300 border-t-slate-500 animate-spin" />
              )}
            </span>
            <span className="min-w-0">
              <span className={row.done ? 'text-slate-600' : 'text-slate-800 font-medium'}>
                {LABELS[key] || key}
              </span>
              {summary && <span className="text-slate-400"> — {summary}</span>}
              {row.done && row.ms != null && row.ms >= 10 && (
                <span className="text-slate-300"> · {row.ms} ms</span>
              )}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

export default PipelineStages;
