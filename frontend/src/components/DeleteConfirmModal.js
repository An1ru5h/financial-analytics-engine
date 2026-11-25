import React, { useEffect } from 'react';

/**
 * Confirmation dialog for permanently deleting one chat conversation, or —
 * with `deleteAll` — every chat in the workspace.
 */
export default function DeleteConfirmModal({
  isOpen,
  chatTitle = 'this conversation',
  deleteAll = false,
  chatCount = 0,
  onClose,
  onConfirm,
}) {
  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-xs animate-in fade-in duration-200"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md bg-white rounded-2xl shadow-2xl border border-slate-200 p-6 overflow-hidden animate-in zoom-in-95 duration-200"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start gap-4">
          <div className="w-10 h-10 rounded-full bg-rose-50 border border-rose-100 text-rose-600 flex items-center justify-center shrink-0">
            <svg
              xmlns="http://www.w3.org/2000/svg"
              width="20"
              height="20"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M3 6h18" />
              <path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6" />
              <path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2" />
              <line x1="10" x2="10" y1="11" y2="17" />
              <line x1="14" x2="14" y1="11" y2="17" />
            </svg>
          </div>

          <div className="flex-1 min-w-0">
            {deleteAll ? (
              <>
                <h3 className="text-base font-semibold text-slate-900">Delete all chats?</h3>
                <p className="text-sm text-slate-500 mt-1.5 leading-relaxed">
                  This will permanently delete{' '}
                  <strong className="text-slate-800 font-semibold">
                    {chatCount === 1 ? '1 chat' : `all ${chatCount} chats`}
                  </strong>
                  , including archived ones, and every financial query in them for everyone in this workspace. This action cannot be undone.
                </p>
              </>
            ) : (
              <>
                <h3 className="text-base font-semibold text-slate-900">Delete chat?</h3>
                <p className="text-sm text-slate-500 mt-1.5 leading-relaxed">
                  Are you sure you want to delete{' '}
                  <strong className="text-slate-800 font-semibold truncate block">
                    &ldquo;{chatTitle}&rdquo;
                  </strong>
                  This will permanently delete this conversation and all associated financial queries. This action cannot be undone.
                </p>
              </>
            )}
          </div>
        </div>

        {/* Action Buttons */}
        <div className="flex items-center justify-end gap-3 mt-6">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 text-xs font-semibold text-slate-600 hover:text-slate-800 hover:bg-slate-100 rounded-xl transition-colors"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => {
              onConfirm();
              onClose();
            }}
            className="px-4 py-2 text-xs font-semibold text-white bg-rose-600 hover:bg-rose-700 active:scale-95 rounded-xl shadow-xs shadow-rose-500/20 transition-all flex items-center gap-1.5"
          >
            <svg
              xmlns="http://www.w3.org/2000/svg"
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M3 6h18" />
              <path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6" />
            </svg>
            <span>{deleteAll ? 'Delete all' : 'Delete'}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
