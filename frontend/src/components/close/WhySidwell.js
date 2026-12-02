import React from 'react';

const GAPS = [
  {
    tool: 'Your ERP',
    gap: 'Closes the books. It was never built to explain them.',
  },
  {
    tool: 'BI dashboards',
    gap: "Show what moved, not why, and don't write anything.",
  },
  {
    tool: 'Spreadsheets and generic AI',
    gap: "One gets you there by hand, over days. The other writes fluently and can't prove a single figure, and one made-up number in a board pack ends trust in the tool.",
  },
];

/**
 * The problem Sidwell solves, and why the tools a finance team already has
 * don't solve it. Shown on the home screen.
 */
export default function WhySidwell({ compact = false }) {
  return (
    <section aria-labelledby="why-sidwell-h" className="w-full">
      <div className="mb-3">
        <h2 id="why-sidwell-h" className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
          Why current tools don't fix it
        </h2>
        {!compact && (
          <p className="text-xs text-slate-600 mt-1 leading-relaxed">
            Once the books are closed, the month-end write-up is still done by hand, and the explanation
            that reaches leadership can't be traced back to the ledger it came from.
          </p>
        )}
      </div>
      <ul className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
        {GAPS.map((g) => (
          <li key={g.tool} className="rounded-xl border border-slate-200 bg-white p-3.5">
            <p className="text-xs font-semibold text-slate-800">{g.tool}</p>
            <p className="text-[11px] text-slate-600 mt-1 leading-snug">{g.gap}</p>
          </li>
        ))}
      </ul>
      <div className="mt-2.5 rounded-xl border border-slate-900 bg-slate-900 px-4 py-3 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-1.5">
        <p className="text-xs font-semibold text-white">Sidwell: explained numbers you can prove.</p>
        <p className="text-[11px] text-slate-300">
          Code computes from tied-out data · AI writes the why · every line links to its source · a person signs off.
        </p>
      </div>
    </section>
  );
}
