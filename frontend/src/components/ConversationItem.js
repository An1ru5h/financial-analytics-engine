import React, { useRef } from 'react';

/**
 * Individual conversation row in the sidebar / drawer.
 * Includes hover 3-dots button that opens the context menu with Rename, Archive, and Delete.
 */
export default function ConversationItem({
  conversation,
  isActive,
  isExpanded = true,
  onSelect,
  onOpenMenu,
}) {
  const triggerRef = useRef(null);

  const handleMenuClick = (e) => {
    e.stopPropagation();
    if (triggerRef.current) {
      const rect = triggerRef.current.getBoundingClientRect();
      onOpenMenu(conversation, {
        top: Math.min(rect.bottom + 4, window.innerHeight - 150),
        left: Math.min(rect.left, window.innerWidth - 190),
      });
    }
  };

  const handleContextMenu = (e) => {
    e.preventDefault();
    e.stopPropagation();
    onOpenMenu(conversation, {
      top: Math.min(e.clientY, window.innerHeight - 150),
      left: Math.min(e.clientX, window.innerWidth - 190),
    });
  };

  return (
    <div
      onClick={() => onSelect(conversation)}
      onContextMenu={handleContextMenu}
      className={`group relative w-full flex items-center rounded-xl transition-all duration-200 text-left overflow-hidden cursor-pointer select-none ${
        isActive
          ? 'bg-slate-200/90 text-slate-900 font-semibold shadow-xs'
          : 'text-slate-600 hover:bg-slate-200/50 hover:text-slate-900'
      } ${isExpanded ? 'px-2.5 py-2 space-x-2' : 'h-10 justify-center'}`}
      title={conversation.title || 'Untitled conversation'}
    >
      {/* Icon */}
      <div className="w-4 h-4 flex items-center justify-center shrink-0 text-slate-400 group-hover:text-slate-600 transition-colors">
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
          <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
        </svg>
      </div>

      {/* Title */}
      <span
        className={`text-xs truncate flex-1 transition-all duration-300 ${
          isExpanded ? 'opacity-100' : 'opacity-0 max-w-0 pointer-events-none'
        }`}
      >
        {conversation.title || 'Untitled conversation'}
      </span>

      {/* 3-dots action button */}
      {isExpanded && (
        <button
          ref={triggerRef}
          type="button"
          onClick={handleMenuClick}
          aria-label="Conversation options"
          className="opacity-0 group-hover:opacity-100 p-1 hover:bg-slate-300/60 rounded-md text-slate-500 hover:text-slate-800 transition-all shrink-0 cursor-pointer"
        >
          <svg
            xmlns="http://www.w3.org/2000/svg"
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <circle cx="12" cy="12" r="1" />
            <circle cx="19" cy="12" r="1" />
            <circle cx="5" cy="12" r="1" />
          </svg>
        </button>
      )}
    </div>
  );
}
