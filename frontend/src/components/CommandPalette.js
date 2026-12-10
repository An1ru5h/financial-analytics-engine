import React, { useEffect, useMemo, useRef, useState } from 'react';
import { NavIcon } from './nav';

/**
 * Ctrl+K / ⌘K: jump to any page, start a chat, or reopen a recent one without
 * hunting through the sidebar. Typing a question that matches nothing offers
 * to ask it straight away.
 */
export default function CommandPalette({ isOpen, onClose, groups, conversations = [], onGo, onOpenChat, onAsk }) {
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const inputRef = useRef(null);

  useEffect(() => {
    if (isOpen) {
      setQuery('');
      setActive(0);
      // After the dialog has painted.
      setTimeout(() => inputRef.current?.focus(), 0);
    }
  }, [isOpen]);

  const items = useMemo(() => {
    const q = query.trim().toLowerCase();
    const match = (...texts) => !q || texts.some((t) => (t || '').toLowerCase().includes(q));
    const pages = groups.flatMap((g) => g.items
      .filter((it) => match(it.label, it.hint, g.label))
      .map((it) => ({ key: `view:${it.view}`, section: 'Go to', label: it.label, hint: it.hint, icon: it.view, run: () => onGo(it.view) })));
    const chats = conversations
      .filter((c) => match(c.title))
      .slice(0, q ? 8 : 5)
      .map((c) => ({ key: `chat:${c.id}`, section: 'Recent chats', label: c.title || 'Untitled chat', icon: 'chat', run: () => onOpenChat(c) }));
    const out = [...pages, ...chats];
    if (q) {
      out.push({ key: 'ask', section: 'Ask', label: `Ask Sidwell: “${query.trim()}”`, icon: 'search', run: () => onAsk(query.trim()) });
    } else {
      out.unshift({ key: 'new', section: 'Go to', label: 'New chat', hint: 'Start a fresh question', icon: 'plus', run: () => onGo('new-chat') });
    }
    return out;
  }, [query, groups, conversations, onGo, onOpenChat, onAsk]);

  useEffect(() => { setActive(0); }, [query]);

  if (!isOpen) return null;

  const choose = (item) => { onClose(); item.run(); };
  const onKeyDown = (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive((a) => Math.min(a + 1, items.length - 1)); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
    else if (e.key === 'Enter' && items[active]) { e.preventDefault(); choose(items[active]); }
    else if (e.key === 'Escape') { e.preventDefault(); onClose(); }
  };

  let lastSection = null;
  return (
    <div className="fixed inset-0 z-[60] flex items-start justify-center pt-[12vh] px-4" role="dialog" aria-modal="true" aria-label="Jump to">
      <div className="absolute inset-0 bg-slate-900/30" onClick={onClose} />
      <div className="relative w-full max-w-lg bg-white rounded-xl shadow-2xl border border-slate-200 overflow-hidden">
        <div className="flex items-center gap-2 px-3 border-b border-slate-100">
          <NavIcon name="search" className="text-slate-400" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Jump to a page or chat, or type a question…"
            aria-label="Search pages and chats"
            className="flex-1 py-3 text-sm bg-transparent focus:outline-none"
          />
          <kbd className="text-[10px] text-slate-400 border border-slate-200 rounded px-1.5 py-0.5">Esc</kbd>
        </div>
        <ul className="max-h-[50vh] overflow-y-auto py-1.5" role="listbox">
          {items.map((it, i) => {
            const header = it.section !== lastSection ? it.section : null;
            lastSection = it.section;
            return (
              <React.Fragment key={it.key}>
                {header && <li className="px-3 pt-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">{header}</li>}
                <li role="option" aria-selected={i === active}>
                  <button
                    type="button"
                    onMouseEnter={() => setActive(i)}
                    onClick={() => choose(it)}
                    className={`w-full flex items-center gap-2.5 px-3 py-1.5 text-left text-[13px] ${i === active ? 'bg-slate-100 text-slate-900' : 'text-slate-700'}`}
                  >
                    <NavIcon name={it.icon} size={14} className="text-slate-500" />
                    <span className="truncate font-medium">{it.label}</span>
                    {it.hint && <span className="ml-auto pl-3 text-[11px] text-slate-400 truncate">{it.hint}</span>}
                  </button>
                </li>
              </React.Fragment>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
