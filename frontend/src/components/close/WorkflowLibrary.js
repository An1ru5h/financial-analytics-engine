import React from 'react';
import { WORKFLOWS } from '../../data/workflows';

function WorkflowCard({ wf, onOpen }) {
  const available = wf.status === 'available';
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 flex flex-col gap-3 hover:border-slate-300 transition-colors">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-semibold text-slate-500">{wf.when}</span>
        {available ? (
          <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-800">Available</span>
        ) : (
          <span className="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-slate-50 text-slate-500 border border-slate-200">Coming soon</span>
        )}
      </div>
      <div>
        <h3 className="text-base font-semibold text-slate-900 tracking-tight">{wf.title}</h3>
        <p className="text-sm text-slate-600 mt-1 leading-relaxed">{wf.description}</p>
      </div>
      <div className="mt-auto flex items-center justify-between gap-3 pt-2 border-t border-slate-100">
        <span className="text-xs text-slate-500">
          {wf.steps} steps · {wf.output}
        </span>
        <button
          type="button"
          onClick={() => onOpen(wf)}
          disabled={!available}
          className="text-sm font-semibold px-3.5 py-2 rounded-xl bg-slate-900 text-white hover:bg-slate-700 disabled:bg-slate-100 disabled:text-slate-400 transition-colors"
        >
          {available ? 'Open' : 'Soon'}
        </button>
      </div>
    </div>
  );
}

/** Harvey-style library of ready-made, multi-step finance workflows. */
export default function WorkflowLibrary({ onOpenWorkflow }) {
  return (
    <div className="flex-1 overflow-y-auto bg-white">
      <div className="max-w-5xl mx-auto px-4 md:px-8 py-8 md:py-10">
        <div className="mb-8">
          <h1 className="text-2xl md:text-3xl font-bold text-slate-900 tracking-tight">Workflows</h1>
          <p className="text-sm text-slate-600 mt-2 max-w-2xl leading-relaxed">
            Ready-made steps for the monthly cycle. Each one computes the numbers in code, has Sidwell write the explanation
            with sources, and stops for a person wherever a decision matters.
          </p>
          <p className="text-xs text-slate-500 mt-2">Month-end close runs on your connected ledger today; the others are on the way.</p>
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {WORKFLOWS.map((wf) => (
            <WorkflowCard key={wf.id} wf={wf} onOpen={onOpenWorkflow} />
          ))}
        </div>
      </div>
    </div>
  );
}
