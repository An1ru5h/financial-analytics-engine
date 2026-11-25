import React, { useEffect } from 'react';

/**
 * Floating feedback toast with optional 'Undo' button.
 */
export default function Toast({ message, undoAction, onClose, duration = 5000 }) {
  useEffect(() => {
    if (!message) return;
    const timer = setTimeout(() => {
      onClose();
    }, duration);
    return () => clearTimeout(timer);
  }, [message, duration, onClose]);

  if (!message) return null;

  return (
    <div className="fixed bottom-5 right-5 z-50 flex items-center gap-3 px-4 py-3 bg-[#1e293b] text-white rounded-xl shadow-2xl border border-slate-700/80 animate-in slide-in-from-bottom-5 duration-200 select-none">
      <div className="w-5 h-5 rounded-full bg-blue-500/20 text-blue-400 flex items-center justify-center shrink-0">
        <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
          <polyline points="20 6 9 17 4 12" />
        </svg>
      </div>

      <span className="text-xs font-medium text-slate-200">{message}</span>

      {undoAction && (
        <button
          onClick={() => {
            undoAction();
            onClose();
          }}
          className="ml-1 px-2.5 py-1 text-xs font-bold text-amber-400 hover:text-amber-300 hover:bg-white/10 rounded-lg transition-colors cursor-pointer"
        >
          Undo
        </button>
      )}

      <button
        onClick={onClose}
        className="text-slate-400 hover:text-white p-0.5 rounded transition-colors ml-1"
        title="Dismiss"
      >
        <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <line x1="18" y1="6" x2="6" y2="18" />
          <line x1="6" y1="6" x2="18" y2="18" />
        </svg>
      </button>
    </div>
  );
}
