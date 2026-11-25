import React from 'react';
import useDialog from './useDialog';
import { Spinner } from './ConnectorStatusBadge';

/** Confirmation step for destructive connector actions (e.g. disconnect). */
export default function ConfirmDialog({ isOpen, title, body, confirmLabel = 'Confirm', busy = false, onConfirm, onClose }) {
  const ref = useDialog(isOpen, busy ? () => {} : onClose);
  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-xs"
      onClick={busy ? undefined : onClose}
    >
      <div
        ref={ref}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="connector-confirm-title"
        aria-describedby="connector-confirm-body"
        className="w-full max-w-md bg-white rounded-2xl shadow-2xl border border-slate-200 p-6"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start gap-4">
          <div className="w-10 h-10 rounded-full bg-rose-50 border border-rose-100 text-rose-600 flex items-center justify-center shrink-0">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M18.36 6.64a9 9 0 1 1-12.73 0" />
              <line x1="12" y1="2" x2="12" y2="12" />
            </svg>
          </div>
          <div className="flex-1 min-w-0">
            <h3 id="connector-confirm-title" className="text-base font-semibold text-slate-900">{title}</h3>
            <div id="connector-confirm-body" className="text-sm text-slate-500 mt-1.5 leading-relaxed space-y-2">{body}</div>
          </div>
        </div>
        <div className="flex items-center justify-end gap-3 mt-6">
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            data-autofocus
            className="px-4 py-2 text-xs font-semibold text-slate-600 hover:text-slate-800 hover:bg-slate-100 rounded-xl transition-colors disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={busy}
            className="px-4 py-2 text-xs font-semibold text-white bg-rose-600 hover:bg-rose-700 rounded-xl transition-colors flex items-center gap-1.5 disabled:opacity-70"
          >
            {busy && <Spinner />}
            <span>{busy ? 'Working…' : confirmLabel}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
