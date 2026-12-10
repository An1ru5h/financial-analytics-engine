import React from 'react';

// Each one sends a prompt the chat engine already handles.
const PROMPTS = [
  { title: 'Why did Engineering overspend?', subtitle: 'The February cloud spike, and the reason behind it', prompt: 'Why did Engineering go over budget in February 2026?' },
  { title: 'Budget vs actuals by department', subtitle: 'Who is over, who is under, and by how much', prompt: 'Show actual vs budget by department for 2026' },
  { title: 'Is revenue tracking to plan?', subtitle: 'Month by month, and what drove the beat', prompt: 'How is revenue tracking vs plan in 2026, month by month?' },
  { title: 'This year vs last year', subtitle: 'Spend by department, 2026 against 2025', prompt: 'Compare 2026 expenses to 2025 by department' },
];

/**
 * The empty chat. Kept to one screen: a line on what to ask, four starters,
 * and the input below. Workflows and the product pitch live elsewhere (the
 * sidebar and the landing site), so they no longer push the starters down.
 */
function SuggestedPrompts({ onSelectPrompt }) {
  return (
    <div className="flex flex-col justify-center min-h-full w-full mx-auto py-4 gap-4">
      <div>
        <h1 className="text-xl font-semibold text-slate-900 tracking-tight">Ask about your numbers</h1>
        <p className="text-sm text-slate-500 mt-0.5">Plain English works. Each answer shows how it was computed.</p>
      </div>
      <section aria-label="Suggested questions" className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        {PROMPTS.map((item) => (
          <button
            key={item.title}
            type="button"
            onClick={() => onSelectPrompt(item.prompt)}
            className="text-left px-3.5 py-2.5 rounded-lg border border-slate-200 bg-white hover:border-slate-400 hover:bg-slate-50 transition-colors"
          >
            <span className="block text-[13px] font-semibold text-slate-900">{item.title}</span>
            <span className="block text-xs text-slate-500 mt-0.5 leading-snug">{item.subtitle}</span>
          </button>
        ))}
      </section>
    </div>
  );
}

export default SuggestedPrompts;
