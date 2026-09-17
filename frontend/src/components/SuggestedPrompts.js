import React from 'react';

function SuggestedPrompts({ onSelectPrompt }) {
  const prompts = [
    {
      title: "Budget vs Actuals Waterfall",
      subtitle: "Department variance bridge and cost drivers",
      prompt: "Show a financial waterfall bridge from Budget to Actuals by department",
      icon: (
        <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-blue-600">
          <line x1="18" y1="20" x2="18" y2="10" />
          <line x1="12" y1="20" x2="12" y2="4" />
          <line x1="6" y1="20" x2="6" y2="14" />
        </svg>
      ),
      badge: "CFO Favorite"
    },
    {
      title: "Top 5 Vendor Concentration",
      subtitle: "Operational spend breakdown & supplier risk",
      prompt: "Vendor Concentration: Who are your client’s top 5 vendors by operational spend?",
      icon: (
        <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-indigo-600">
          <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
          <circle cx="9" cy="7" r="4" />
          <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
          <path d="M16 3.13a4 4 0 0 1 0 7.75" />
        </svg>
      ),
      badge: "FP&A"
    },
    {
      title: "Anomaly & Risk Audit",
      subtitle: "Unbudgeted expenses & statistical outliers",
      prompt: "Unbudgeted Spend Audit: Surface missing actuals and statistical anomalies",
      icon: (
        <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-amber-600">
          <path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
          <line x1="12" y1="9" x2="12" y2="13" />
          <line x1="12" y1="17" x2="12.01" y2="17" />
        </svg>
      ),
      badge: "Audit Trail"
    },
    {
      title: "Monthly Spend Trajectory",
      subtitle: "Annual run-rate and regional expense trends",
      prompt: "What is your client’s monthly spending trajectory and run-rate this year?",
      icon: (
        <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-emerald-600">
          <polyline points="22 7 13.5 15.5 8.5 10.5 2 17" />
          <polyline points="16 7 22 7 22 13" />
        </svg>
      ),
      badge: "Trends"
    }
  ];

  return (
    <div className="flex flex-col items-center justify-center h-full w-full max-w-2xl mx-auto px-4 py-8">
      {/* Header */}
      <div className="text-center mb-6 space-y-2">
        <div className="inline-flex items-center gap-1.5 px-3 py-0.5 rounded-full bg-blue-50 border border-blue-200/80 text-blue-700 text-[11px] font-semibold">
          <span className="w-1.5 h-1.5 rounded-full bg-blue-600 animate-pulse"></span>
          Financial Decision Support
        </div>
        <h1 className="text-xl md:text-2xl font-bold text-slate-900 tracking-tight">How can I help with your client’s financial data today?</h1>
        <p className="text-xs text-slate-500 max-w-md mx-auto">Deterministic variance analysis, vendor intelligence, and verified audit lineage.</p>
      </div>
      
      {/* 4 Focused Prompt Cards (2x2 Grid) */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 w-full">
        {prompts.map((item, idx) => (
          <button
            key={idx}
            onClick={() => onSelectPrompt(item.prompt)}
            className="text-left p-3.5 rounded-xl border border-slate-200/90 bg-white hover:bg-blue-50/40 hover:border-blue-300 hover:shadow-xs transition-all group flex flex-col justify-between"
          >
            <div className="flex items-start justify-between gap-2 mb-2">
              <div className="w-7 h-7 rounded-lg bg-slate-50 border border-slate-200/80 flex items-center justify-center shrink-0 group-hover:scale-105 transition-transform">
                {item.icon}
              </div>
              <span className="text-[10px] font-medium bg-slate-100 text-slate-600 px-1.5 py-0.5 rounded border border-slate-200/60 shrink-0">
                {item.badge}
              </span>
            </div>
            <div>
              <h4 className="text-xs font-semibold text-slate-800 group-hover:text-blue-600 transition-colors">
                {item.title}
              </h4>
              <p className="text-[11px] text-slate-500 mt-0.5 leading-snug">
                {item.subtitle}
              </p>
            </div>
          </button>
        ))}
      </div>
    </div>
  );
}

export default SuggestedPrompts;
