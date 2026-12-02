import React from 'react';
import WhySidwell from './close/WhySidwell';
import { WORKFLOWS } from '../data/workflows';

function SuggestedPrompts({ onSelectPrompt, onOpenWorkflow, onBrowseWorkflows }) {
  // Each card sends a prompt the chat engine already handles.
  const prompts = [
    {
      title: 'Why did Engineering overspend?',
      subtitle: 'The February cloud spike, explained with the business reason behind it',
      prompt: 'Why did Engineering go over budget in February 2026?',
    },
    {
      title: 'Budget vs actuals by department',
      subtitle: 'Who is over, who is under, and by how much this year',
      prompt: 'Show actual vs budget by department for 2026',
    },
    {
      title: 'Is revenue tracking to plan?',
      subtitle: 'Monthly revenue against plan, and what drove the beat',
      prompt: 'How is revenue tracking vs plan in 2026, month by month?',
    },
    {
      title: 'This year vs last year',
      subtitle: 'Spend by department, 2026 against 2025',
      prompt: 'Compare 2026 expenses to 2025 by department',
    },
  ];
  const featured = WORKFLOWS.slice(0, 3);

  return (
    <div className="flex flex-col justify-center min-h-full w-full mx-auto px-1 py-6 gap-8">
      {/* Header */}
      <div className="space-y-1.5">
        <h1 className="text-2xl md:text-3xl font-bold text-slate-900 tracking-tight">What do you need to get done?</h1>
        <p className="text-sm text-slate-600">Run a close workflow, or ask about your numbers — the questions below are a good place to start.</p>
      </div>

      {/* Workflows */}
      {onOpenWorkflow && (
        <section aria-labelledby="home-wf-h">
          <div className="flex items-center justify-between mb-3">
            <h2 id="home-wf-h" className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Workflows</h2>
            {onBrowseWorkflows && (
              <button type="button" onClick={onBrowseWorkflows} className="text-xs font-semibold text-slate-700 hover:text-slate-900">
                All workflows →
              </button>
            )}
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            {featured.map((wf) => (
              <button
                key={wf.id}
                type="button"
                onClick={() => onOpenWorkflow(wf)}
                disabled={wf.status !== 'available'}
                className="text-left p-4 rounded-xl border border-slate-200 bg-white hover:border-slate-400 disabled:hover:border-slate-200 disabled:opacity-60 transition-colors group flex flex-col gap-1.5"
              >
                <span className="text-[11px] font-semibold text-slate-500">
                  {wf.when}{wf.status !== 'available' && ' · Coming soon'}
                </span>
                <span className="text-sm font-semibold text-slate-900">{wf.title}</span>
                <span className="text-xs text-slate-600 leading-snug">{wf.output}</span>
              </button>
            ))}
          </div>
        </section>
      )}

      {/* Quick questions for the chat engine */}
      <section aria-labelledby="home-ask-h">
        <h2 id="home-ask-h" className="text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-3">Ask about your data</h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {prompts.map((item) => (
            <button
              key={item.title}
              type="button"
              onClick={() => onSelectPrompt(item.prompt)}
              className="text-left p-4 rounded-xl border border-slate-200 bg-white hover:border-slate-400 transition-colors"
            >
              <span className="block text-sm font-semibold text-slate-900">{item.title}</span>
              <span className="block text-xs text-slate-600 mt-1 leading-snug">{item.subtitle}</span>
            </button>
          ))}
        </div>
      </section>

      <WhySidwell />
    </div>
  );
}

export default SuggestedPrompts;
