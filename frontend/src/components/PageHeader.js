import React from 'react';

/**
 * The one header every workspace uses: a thin bar with the page name, a
 * one-line description and the page's actions on the right. Kept short on
 * purpose so the work itself starts near the top of the screen.
 *
 * `pl-14 md:pl-5` leaves room for the mobile menu button, which floats over
 * the top-left corner on small screens.
 */
export default function PageHeader({ title, subtitle, badge, actions, children, className = '' }) {
  return (
    <header className={`shrink-0 border-b border-slate-200 bg-white pl-14 pr-4 md:pl-5 md:pr-5 py-2.5 ${className}`}>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 min-h-[36px]">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 min-w-0">
            <h1 className="text-[15px] font-semibold text-slate-900 truncate">{title}</h1>
            {badge}
          </div>
          {subtitle && <p className="text-xs text-slate-500 truncate" title={typeof subtitle === 'string' ? subtitle : undefined}>{subtitle}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2 shrink-0">{actions}</div>}
      </div>
      {children}
    </header>
  );
}
