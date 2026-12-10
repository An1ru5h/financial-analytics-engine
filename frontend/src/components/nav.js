import React from 'react';

// The one list of places in the app. The desktop sidebar, the mobile drawer and
// the Ctrl+K switcher all read it, so they can't drift apart again.
const ICONS = {
  sandbox: <><path d="M9 11l3 3L22 4" /><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" /></>,
  close: <><rect x="3" y="4" width="18" height="17" rx="2" /><path d="M3 9h18M8 2v4M16 2v4" /></>,
  consolidation: <><circle cx="6" cy="6" r="3" /><circle cx="18" cy="6" r="3" /><circle cx="12" cy="18" r="3" /><path d="M8 8l3 7M16 8l-3 7" /></>,
  chat: <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />,
  database: <><ellipse cx="12" cy="5" rx="8" ry="3" /><path d="M4 5v6c0 1.66 3.58 3 8 3s8-1.34 8-3V5" /><path d="M4 11v6c0 1.66 3.58 3 8 3s8-1.34 8-3v-6" /></>,
  documents: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><polyline points="14 2 14 8 20 8" /></>,
  plus: <><path d="M12 5v14" /><path d="M5 12h14" /></>,
  search: <><circle cx="11" cy="11" r="7" /><path d="m21 21-4.3-4.3" /></>,
};

export function NavIcon({ name, size = 16, className = '' }) {
  return (
    <svg xmlns="http://www.w3.org/2000/svg" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className={`shrink-0 ${className}`}>
      {ICONS[name]}
    </svg>
  );
}

export function navGroups({ consolidation = false } = {}) {
  return [
    {
      label: 'Ask',
      items: [{ view: 'chat', label: 'Ask Sidwell', hint: 'Ask about your numbers in plain English' }],
    },
    {
      label: 'Review',
      items: [
        { view: 'sandbox', label: 'Quarter review', hint: 'Tie out a past quarter and explain it' },
        { view: 'close', label: 'Monthly close', hint: 'Reconcile, tie out and approve a month' },
        ...(consolidation ? [{ view: 'consolidation', label: 'Consolidation', hint: 'Combine entities' }] : []),
      ],
    },
    {
      label: 'Data',
      items: [
        { view: 'database', label: 'Data sources', hint: 'Connectors, datasets and previews' },
        { view: 'documents', label: 'Documents', hint: 'Board papers, contracts, policies' },
      ],
    },
  ];
}
