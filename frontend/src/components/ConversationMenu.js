import React, { useEffect, useRef } from 'react';

/**
 * Context menu for chat conversations.
 * Displays exactly:
 * - Rename (pencil icon)
 * - Archive / Unarchive (box archive icon)
 * - Delete (red trash icon)
 */
export default function ConversationMenu({
  isOpen,
  onClose,
  position = { top: 0, left: 0 },
  isArchived = false,
  onRename,
  onArchive,
  onDelete,
}) {
  const menuRef = useRef(null);

  useEffect(() => {
    if (!isOpen) return;

    const handleClickOutside = (e) => {
      if (menuRef.current && !menuRef.current.contains(e.target)) {
        onClose();
      }
    };

    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        onClose();
      }
    };

    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <div
      ref={menuRef}
      style={{
        top: `${position.top}px`,
        left: `${position.left}px`,
      }}
      className="fixed z-50 w-44 bg-[#232326] border border-white/10 rounded-xl shadow-2xl p-1.5 text-sm font-sans select-none animate-in fade-in zoom-in-95 duration-150 backdrop-blur-md"
      role="menu"
      aria-orientation="vertical"
      onClick={(e) => e.stopPropagation()}
    >
      {/* Rename */}
      <button
        onClick={() => {
          onClose();
          onRename();
        }}
        className="w-full flex items-center gap-3 px-3 py-2 text-slate-100 hover:bg-white/10 rounded-lg text-xs font-medium transition-colors text-left group"
        role="menuitem"
      >
        <svg
          xmlns="http://www.w3.org/2000/svg"
          width="15"
          height="15"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          className="text-slate-300 group-hover:text-white shrink-0"
        >
          <path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z" />
          <path d="m15 5 4 4" />
        </svg>
        <span>Rename</span>
      </button>

      {/* Archive / Unarchive */}
      <button
        onClick={() => {
          onClose();
          onArchive();
        }}
        className="w-full flex items-center gap-3 px-3 py-2 text-slate-100 hover:bg-white/10 rounded-lg text-xs font-medium transition-colors text-left group"
        role="menuitem"
      >
        <svg
          xmlns="http://www.w3.org/2000/svg"
          width="15"
          height="15"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          className="text-slate-300 group-hover:text-white shrink-0"
        >
          <rect width="20" height="5" x="2" y="3" rx="1" />
          <path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8" />
          <path d="M10 12h4" />
        </svg>
        <span>{isArchived ? 'Unarchive' : 'Archive'}</span>
      </button>

      {/* Delete (danger in red) */}
      <button
        onClick={() => {
          onClose();
          onDelete();
        }}
        className="w-full flex items-center gap-3 px-3 py-2 text-rose-400 hover:text-rose-300 hover:bg-rose-500/15 rounded-lg text-xs font-medium transition-colors text-left group"
        role="menuitem"
      >
        <svg
          xmlns="http://www.w3.org/2000/svg"
          width="15"
          height="15"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          className="text-rose-400 group-hover:text-rose-300 shrink-0"
        >
          <path d="M3 6h18" />
          <path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6" />
          <path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2" />
          <line x1="10" x2="10" y1="11" y2="17" />
          <line x1="14" x2="14" y1="11" y2="17" />
        </svg>
        <span>Delete</span>
      </button>
    </div>
  );
}
