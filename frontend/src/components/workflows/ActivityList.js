import React from 'react';

/**
 * Compact list of recent activity events for a connection or workflow.
 * Shows a timestamped list when events exist, or a friendly empty state.
 */
export default function ActivityList({ events = [], compact = false, emptyText = 'No activity yet.' }) {
  if (!events || events.length === 0) {
    return <p className="text-xs text-slate-400 italic py-2">{emptyText}</p>;
  }

  return (
    <ul className={`space-y-${compact ? '1' : '2'}`}>
      {events.map((evt, i) => (
        <li key={evt.id ?? i} className="flex items-start gap-2 text-xs text-slate-600">
          <span className="shrink-0 mt-0.5 w-1.5 h-1.5 rounded-full bg-slate-300" />
          <span className="flex-1">{evt.message || evt.type || 'Event'}</span>
          {evt.timestamp && (
            <time className="shrink-0 text-slate-400 tabular-nums" dateTime={evt.timestamp}>
              {new Date(evt.timestamp).toLocaleString()}
            </time>
          )}
        </li>
      ))}
    </ul>
  );
}
