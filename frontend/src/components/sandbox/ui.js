import React, { createContext, useContext } from 'react';

// Puts real names back in place of tokens ("Customer 001") for display. The
// name list exists only in this browser tab's memory; without it, or with the
// toggle off, this returns text unchanged.
export const NamesContext = createContext((t) => t);
export const useNames = () => useContext(NamesContext);

/** Download text built in the browser as a file. */
export function downloadText(filename, text, type = 'text/plain') {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function aud(n, { cents = true } = {}) {
  if (n == null || Number.isNaN(Number(n))) return '—';
  const v = Number(n);
  const sign = v < 0 ? '−' : '';
  const digits = cents ? 2 : 0;
  return `${sign}A$${Math.abs(v).toLocaleString('en-AU', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}

export function audSigned(n) {
  if (n == null) return '—';
  return `${n > 0 ? '+' : ''}${aud(n)}`;
}

export function monthName(m) {
  if (!m) return '';
  const [y, mo] = m.split('-').map(Number);
  return new Date(Date.UTC(y, mo - 1, 1)).toLocaleDateString('en-AU', { month: 'short', year: 'numeric', timeZone: 'UTC' });
}

export function duration(seconds) {
  const s = Math.max(0, Math.floor(seconds || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (h) return `${h}h ${String(m).padStart(2, '0')}m`;
  return `${m}m ${String(sec).padStart(2, '0')}s`;
}

const TONES = {
  slate: 'bg-slate-100 text-slate-700',
  green: 'bg-emerald-50 text-emerald-800 ring-1 ring-emerald-200',
  red: 'bg-rose-50 text-rose-800 ring-1 ring-rose-200',
  amber: 'bg-amber-50 text-amber-900 ring-1 ring-amber-200',
  blue: 'bg-blue-50 text-blue-800 ring-1 ring-blue-200',
  dark: 'bg-slate-900 text-white',
};

export function Badge({ tone = 'slate', children, title }) {
  return (
    <span title={title} className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold whitespace-nowrap ${TONES[tone]}`}>
      {children}
    </span>
  );
}

export function StatusBadge({ status }) {
  if (status === 'Confirmed') return <Badge tone="green" title="Read straight off the data">Confirmed</Badge>;
  if (status === 'Likely') return <Badge tone="amber" title="Inferred, for example from your company context">Likely</Badge>;
  if (status === 'Needs checking') return <Badge tone="blue" title="Matches your notes, but the ledger doesn't confirm it">Needs checking</Badge>;
  return <Badge>{status}</Badge>;
}

export function Card({ children, className = '' }) {
  return <div className={`bg-white border border-slate-200 rounded-2xl ${className}`}>{children}</div>;
}

export function Button({ variant = 'primary', className = '', ...props }) {
  const styles = {
    primary: 'bg-slate-900 text-white hover:bg-slate-800 disabled:bg-slate-300',
    secondary: 'bg-white text-slate-800 border border-slate-300 hover:bg-slate-50 disabled:text-slate-400',
    ghost: 'text-slate-700 hover:bg-slate-100 disabled:text-slate-400',
    link: 'text-blue-700 hover:text-blue-900 underline-offset-2 hover:underline px-0 py-0',
  };
  return (
    <button
      type="button"
      className={`inline-flex items-center justify-center gap-1.5 rounded-lg text-sm font-semibold transition-colors disabled:cursor-not-allowed ${variant === 'link' ? '' : 'px-3.5 py-2'} ${styles[variant]} ${className}`}
      {...props}
    />
  );
}

export function StepHeader({ number, title, children }) {
  return (
    <div className="mb-4">
      <h2 className="text-lg font-semibold text-slate-900">
        <span className="text-slate-400 font-medium mr-2 tabular-nums">{number}.</span>{title}
      </h2>
      {children && <p className="text-sm text-slate-600 mt-1 max-w-3xl leading-relaxed">{children}</p>}
    </div>
  );
}

export function Stat({ label, value, sub, tone }) {
  const color = tone === 'red' ? 'text-rose-700' : tone === 'green' ? 'text-emerald-700' : 'text-slate-900';
  return (
    <div className="px-4 py-3">
      <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">{label}</p>
      <p className={`text-2xl font-bold tabular-nums mt-0.5 ${color}`}>{value}</p>
      {sub && <p className="text-xs text-slate-500 mt-0.5">{sub}</p>}
    </div>
  );
}
