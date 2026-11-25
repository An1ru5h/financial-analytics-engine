import React from 'react';
import { STATES } from './connectorState';

export function Spinner({ className = 'w-3 h-3' }) {
  return (
    <svg className={`animate-spin ${className}`} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="10" stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" />
      <path d="M22 12a10 10 0 0 0-10-10" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}

export default function ConnectorStatusBadge({ state, label }) {
  const s = STATES[state] || STATES.unverified;
  return (
    <span
      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold border whitespace-nowrap ${s.badge}`}
    >
      {s.busy ? <Spinner className="w-2.5 h-2.5" /> : <span className={`w-1.5 h-1.5 rounded-full ${s.dot}`} aria-hidden="true" />}
      {label || s.label}
    </span>
  );
}
