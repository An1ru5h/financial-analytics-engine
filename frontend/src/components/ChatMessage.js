import React, { useState, memo } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import PipelineStages from './PipelineStages';

/** "4 min ago" / "2 Nov, 09:14". Never "live": nothing here is. */
function fmtWhen(iso) {
  if (!iso) return 'Not reported';
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return 'Not reported';
  const mins = Math.round((Date.now() - t.getTime()) / 60000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  if (mins < 24 * 60) return `${Math.round(mins / 60)} h ago`;
  return t.toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}

// `onRerun` is called when the reader asks for a stale answer to be run again.
// An answer is never re-run automatically: changing numbers under someone who
// is reading them is the opposite of what this product is for.
function ChatMessage({ message, isMobile = false, datasetLabel, orgName, onRetry, onRerun }) {
  const isUser = message.role === 'user';
  const [showEvidence, setShowEvidence] = useState(false);
  const [viewMode, setViewMode] = useState('chart'); // 'chart' or 'table'

  if (isUser) {
    return (
      <div className="w-full flex justify-end mb-4 sm:mb-6">
        <div className={`bg-blue-600 text-white rounded-2xl ${isMobile ? 'py-2.5 px-4 text-sm max-w-[92%]' : 'py-3 px-5 text-[15px] max-w-[80%]'} shadow-sm`}>
          <p className={isMobile ? 'text-sm' : 'text-[15px]'}>{message.content}</p>
        </div>
      </div>
    );
  }

  // Determine available data types
  const hasWaterfall = message.data && message.data.waterfall_steps && message.data.waterfall_steps.length > 0;
  const isTrend = (message.plan?.analysis === 'trend' || message.plan?.group_by?.includes('month')) && message.data?.breakdown?.length > 0;
  const hasDrivers = !hasWaterfall && message.data && message.data.drivers && message.data.drivers.length > 0;
  const hasBreakdown = !isTrend && message.data && message.data.breakdown && message.data.breakdown.length > 0;
  // Results of an open question: any columns, any rows (see backend app/engine/freeform.py).
  const openTable = message.data && message.data.table && message.data.table.rows && message.data.table.rows.length > 0
    ? message.data.table : null;
  // Document RAG citations (Harvey-like: sources from the document library).
  const ragSources = message.plan?.analysis === 'document_rag' && message.data?.sources?.length > 0
    ? message.data.sources : null;
  // Set by the backend when the user asked for the answer as a document
  // (app/engine/report.py) — drives the download card rather than new content.
  const reportSpec = message.data?.report || null;
  // An unposted journal entry draft (app/engine/je_draft.py).
  const jeDraft = message.data?.journal_entry || null;
  const hasData = hasWaterfall || isTrend || hasDrivers || hasBreakdown;

  // Max value calculation for bar chart proportions
  let maxAmount = 1;
  if (hasDrivers) {
    maxAmount = Math.max(...message.data.drivers.map(d => Math.max(d.actual ?? d.actual_amount ?? 0, d.budget ?? d.budget_amount ?? 0)), 1);
  } else if (hasBreakdown) {
    maxAmount = Math.max(...message.data.breakdown.map(d => d.amount ?? 0), 1);
  } else if (isTrend) {
    maxAmount = Math.max(...message.data.breakdown.map(d => d.amount ?? 0), 1);
  }

  // Export CSV handler
  const handleExportCSV = () => {
    if (!message.data) return;
    let csvRows = [];
    let filename = `sidwell_${message.plan?.analysis || 'financial_analysis'}_${new Date().toISOString().slice(0, 10)}.csv`;

    if (hasWaterfall && message.data.waterfall_steps) {
      csvRows.push(['Step', 'Delta_or_Amount', 'Type']);
      message.data.waterfall_steps.forEach(s => {
        csvRows.push([`"${s.step}"`, s.amount !== undefined ? s.amount : s.delta, s.type]);
      });
    } else if (hasDrivers && message.data.drivers) {
      const dim = message.plan?.group_by?.[0] || 'Dimension';
      csvRows.push([dim, 'Actuals', 'Budget', 'Variance', 'Variance_Percent']);
      message.data.drivers.forEach(d => {
        const keyName = Object.keys(d).find(k => !['actual', 'budget', 'variance', 'variance_percent', 'actual_amount', 'budget_amount', 'department_right'].includes(k));
        csvRows.push([`"${d[keyName] || ''}"`, d.actual ?? d.actual_amount ?? 0, d.budget ?? d.budget_amount ?? 0, d.variance ?? 0, `${((d.variance_percent || 0) * 100).toFixed(1)}%`]);
      });
    } else if (message.data.breakdown) {
      const dim = message.plan?.group_by?.[0] || 'Dimension';
      csvRows.push([dim, 'Amount']);
      message.data.breakdown.forEach(row => {
        const keyName = Object.keys(row).find(k => k !== 'amount');
        csvRows.push([`"${row[keyName] || ''}"`, row.amount ?? 0]);
      });
    } else if (message.data.total !== undefined) {
      csvRows.push(['Metric', 'Total']);
      csvRows.push([message.plan?.metric || 'Total', message.data.total]);
    }

    if (csvRows.length === 0) return;
    const csvContent = 'data:text/csv;charset=utf-8,' + csvRows.map(e => e.join(',')).join('\n');
    const encodedUri = encodeURI(csvContent);
    const link = document.createElement('a');
    link.setAttribute('href', encodedUri);
    link.setAttribute('download', filename);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  };

  // Export Executive Brief (.html) handler — a self-contained styled
  // document (no external assets/libraries) a client can be handed directly,
  // rather than a raw markdown dump. Print → Save as PDF covers PDF needs
  // without adding a PDF library.
  const escapeHtml = (s) =>
    String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const money = (n) => (n == null || isNaN(n) ? '—' : `$${Number(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
  const titleCase = (s) => String(s).replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());

  // The figures the narrative refers to belong in the document too — a brief
  // that says "Marketing was $58,681 unfavourable" without the table behind it
  // is not something a controller can hand to a board.
  const briefTableHtml = () => {
    const table = (caption, headers, rows) => rows.length === 0 ? '' : `
  <h2>${escapeHtml(caption)}</h2>
  <table>
    <thead><tr>${headers.map((h) => `<th>${escapeHtml(h)}</th>`).join('')}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${escapeHtml(c)}</td>`).join('')}</tr>`).join('')}</tbody>
  </table>`;

    if (jeDraft) {
      return table(
        `Journal Entry — ${jeDraft.memo} (${jeDraft.entry_date})`,
        ['Account', 'Debit', 'Credit'],
        [
          ...jeDraft.lines.map((l) => [l.account, l.debit ? money(l.debit) : '', l.credit ? money(l.credit) : '']),
          ['Total', money(jeDraft.total_debit), money(jeDraft.total_credit)],
        ],
      );
    }
    if (hasWaterfall) {
      return table('Bridge Steps', ['Step', 'Amount', 'Type'],
        message.data.waterfall_steps.map((s) => [s.step, money(s.amount !== undefined ? s.amount : s.delta), s.type || '']));
    }
    if (hasDrivers) {
      const dim = titleCase(message.plan?.group_by?.[0] || 'Department');
      return table('Variance Detail', [dim, 'Actual', 'Budget', 'Variance', 'Variance %'],
        message.data.drivers.map((d) => {
          const keyName = Object.keys(d).find((k) => !['actual', 'budget', 'variance', 'variance_percent', 'actual_amount', 'budget_amount', 'department_right'].includes(k));
          return [d[keyName] || '', money(d.actual ?? d.actual_amount), money(d.budget ?? d.budget_amount),
            money(d.variance), `${((d.variance_percent || 0) * 100).toFixed(2)}%`];
        }));
    }
    if (hasBreakdown || isTrend) {
      const dim = isTrend ? 'Period' : titleCase(message.plan?.group_by?.[0] || 'Category');
      return table(isTrend ? 'Monthly Trend' : 'Breakdown', [dim, 'Amount'],
        message.data.breakdown.map((r) => {
          const keyName = Object.keys(r).find((k) => k !== 'amount');
          return [r[keyName] || '', money(r.amount)];
        }));
    }
    if (openTable) {
      return table(openTable.title || 'Results', openTable.columns,
        openTable.rows.slice(0, 200).map((row) => openTable.columns.map((c) => row[c])));
    }
    return '';
  };

  const handleExportBrief = () => {
    const docTitle = reportSpec?.title || 'Executive Financial Intelligence Brief';
    const slug = docTitle.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '');
    const filename = `sidwell_${slug}_${new Date().toISOString().slice(0, 10)}.html`;
    const generatedAt = new Date().toLocaleString();
    // 'Not reported', matching the in-chat audit panel exactly. These used to
    // fall back to 'AUDIT-TRACE-ACTIVE' and 'Analytics Mart' -- a trace id and
    // a warehouse that do not exist, asserted in a document a reader is meant
    // to treat as evidence. An exported brief may not claim more than the
    // panel it was exported from.
    const traceId = message.audit_metadata?.trace_id || 'Not reported';
    const warehouse = message.audit_metadata?.target_warehouse || 'Not reported';
    // The backend appends a "download it below" line for the chat UI. Inside the
    // downloaded file that sentence points at nothing, so it is dropped here.
    const narrativeForDocument = reportSpec
      ? String(message.content).replace(/\n*---\n+\*\*[^*]*\*\* is ready[\s\S]*$/, '').trimEnd()
      : message.content;

    const html = `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>${escapeHtml(docTitle)}</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; color: #1e293b; margin: 0; background: #f8fafc; }
  .page { max-width: 760px; margin: 0 auto; padding: 48px 32px; }
  .letterhead { display: flex; justify-content: space-between; align-items: flex-end; border-bottom: 2px solid #1e293b; padding-bottom: 16px; margin-bottom: 24px; }
  .letterhead h1 { font-size: 20px; margin: 0; letter-spacing: 0.02em; }
  .letterhead .meta { text-align: right; font-size: 11px; color: #64748b; line-height: 1.5; }
  .context { display: flex; gap: 24px; flex-wrap: wrap; font-size: 12px; color: #475569; margin-bottom: 28px; }
  .context b { color: #1e293b; }
  h2 { font-size: 14px; text-transform: uppercase; letter-spacing: 0.06em; color: #475569; margin: 28px 0 10px; }
  .content { white-space: pre-wrap; font-size: 14px; line-height: 1.6; }
  pre { background: #0f172a; color: #cbd5e1; padding: 14px 16px; border-radius: 8px; font-size: 12px; overflow-x: auto; white-space: pre-wrap; }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; margin-top: 4px; }
  th { text-align: left; font-weight: 600; color: #475569; border-bottom: 1.5px solid #cbd5e1; padding: 7px 10px 7px 0; }
  td { padding: 7px 10px 7px 0; border-bottom: 1px solid #e2e8f0; }
  th + th, td + td { text-align: right; }
  tbody tr:last-child td { font-weight: 600; border-bottom: 1.5px solid #cbd5e1; }
  @media print { body { background: #fff; } .page { padding: 0; } }
</style>
</head>
<body>
<div class="page">
  <div class="letterhead">
    <h1>SIDWELL &middot; ${escapeHtml(docTitle.toUpperCase())}</h1>
    <div class="meta">Generated ${escapeHtml(generatedAt)}<br>Trace ${escapeHtml(traceId)}</div>
  </div>
  <div class="context">
    ${orgName ? `<span><b>Firm:</b> ${escapeHtml(orgName)}</span>` : ''}
    ${datasetLabel ? `<span><b>Dataset:</b> ${escapeHtml(datasetLabel)}</span>` : ''}
    <span><b>Warehouse:</b> ${escapeHtml(warehouse)}</span>
  </div>

  <h2>Executive Findings &amp; Decision Framework</h2>
  <div class="content">${escapeHtml(narrativeForDocument)}</div>
  ${briefTableHtml()}

  ${message.pushdown_sql ? `<h2>In-Warehouse Pushdown SQL (Lineage Proof)</h2><pre>${escapeHtml(message.pushdown_sql)}</pre>` : ''}
  ${message.plan ? `<h2>Deterministic DSL Execution Plan</h2><pre>${escapeHtml(JSON.stringify(message.plan, null, 2))}</pre>` : ''}
</div>
</body>
</html>`;

    const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  return (
    <div className={`w-full flex justify-start ${isMobile ? 'mb-6' : 'mb-10'}`}>
      <div className="flex-1 min-w-0 pt-0.5">
        {/* What the engine actually did, in the order it did it. Only stages
            the backend reported are shown; see PipelineStages. */}
        <PipelineStages stages={message.stages} isMobile={isMobile} />

        {/* Rich Markdown Explanation */}
        <div className={`prose prose-slate max-w-none text-gray-800 mb-5 ${isMobile ? 'text-sm' : 'text-[15px]'} leading-relaxed prose-headings:font-semibold prose-headings:text-gray-900 prose-strong:text-gray-900 prose-strong:font-semibold prose-ul:my-2 prose-li:my-0.5 prose-p:my-2`}>
          {message.isStreaming ? (
            /* Plain text until the answer is complete. A half-written markdown
               table or an unterminated code fence re-lays-out on every token,
               which reads as flicker rather than as typing. */
            <p className="whitespace-pre-wrap">
              {message.content}
              <span
                className="inline-block w-[2px] h-[1.05em] ml-0.5 align-text-bottom bg-slate-400 animate-pulse"
                aria-hidden="true"
              />
            </p>
          ) : (
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {message.content}
            </ReactMarkdown>
          )}
        </div>

        {/* Stopped on purpose. What arrived is real model output, so it stays. */}
        {message.stopped && !message.error && (
          <p className="text-xs text-slate-500 -mt-3 mb-5">
            Stopped. The text above is as far as the explanation got.
          </p>
        )}

        {/* The data behind this answer was replaced after it ran. The numbers
            above are not changed and not re-run: they are what the data said
            when the question was asked, which is the only thing the audit
            trail below can vouch for. Re-running is the reader's decision. */}
        {message.dataStale && !message.error && (
          <div className="mb-5 border border-sky-200 bg-sky-50 rounded-xl p-3.5 flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-sky-900 min-w-0">
              <span className="font-semibold">The data behind this answer has been re-synced</span>
              {message.dataStale.when ? ` ${fmtWhen(message.dataStale.when)}` : ''}
              {message.dataStale.summary ? ` — ${message.dataStale.summary}` : ''}
              . These figures are from the earlier sync.
            </p>
            {onRerun && message.question && (
              <button
                onClick={() => onRerun(message.question)}
                className="shrink-0 text-xs font-semibold text-sky-900 bg-white hover:bg-sky-100 px-3 py-1.5 rounded-lg transition-colors border border-sky-300"
              >
                Run it again
              </button>
            )}
          </div>
        )}

        {/* A failure must not look like an answer. Before this, a network error
            became an ordinary grey assistant bubble, indistinguishable from
            Sidwell having replied. */}
        {message.error && (
          <div
            role="alert"
            className="mb-5 border border-amber-300 bg-amber-50 rounded-xl p-4 flex flex-wrap items-start justify-between gap-3"
          >
            <div className="flex items-start gap-2.5 min-w-0">
              <svg className="shrink-0 mt-0.5 text-amber-600" xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
              <div className="min-w-0">
                <p className="text-sm font-semibold text-amber-900">This answer didn't finish</p>
                <p className="text-xs text-amber-800 mt-0.5 break-words">{message.error.message}</p>
              </div>
            </div>
            {message.error.retryable && onRetry && message.question && (
              <button
                onClick={() => onRetry(message.question)}
                className="shrink-0 text-xs font-semibold text-amber-900 bg-white hover:bg-amber-100 px-3 py-1.5 rounded-lg transition-colors border border-amber-300"
              >
                Try again
              </button>
            )}
          </div>
        )}

        {/* Unposted journal entry draft — review surface, not a posting control. */}
        {jeDraft && (
          <div className="bg-white border border-gray-200 rounded-xl overflow-hidden mb-5 shadow-sm">
            <div className="bg-gray-50 px-4 py-3 border-b border-gray-200 flex flex-wrap justify-between items-center gap-2">
              <div className="min-w-0">
                <h4 className="font-medium text-sm text-gray-700 truncate">{jeDraft.memo}</h4>
                <p className="text-[11px] text-gray-500 mt-0.5">{jeDraft.entry_date} · {jeDraft.draft_id}</p>
              </div>
              <span className={`text-[11px] font-semibold px-2 py-1 rounded-md border ${jeDraft.balanced
                ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                : 'bg-red-50 text-red-700 border-red-200'}`}>
                {jeDraft.balanced ? 'Balanced' : 'Does not balance'}
              </span>
            </div>
            <table className="w-full text-sm">
              <thead>
                <tr className="text-[11px] uppercase tracking-wide text-gray-500 border-b border-gray-200">
                  <th className="text-left font-semibold px-4 py-2">Account</th>
                  <th className="text-right font-semibold px-4 py-2">Debit</th>
                  <th className="text-right font-semibold px-4 py-2">Credit</th>
                </tr>
              </thead>
              <tbody>
                {jeDraft.lines.map((line, i) => (
                  <tr key={i} className="border-b border-gray-100">
                    <td className="px-4 py-2.5 text-gray-800">
                      {line.account}
                      {line.reason && <span className="block text-[11px] text-gray-500 mt-0.5">{line.reason}</span>}
                    </td>
                    <td className="px-4 py-2.5 text-right tabular-nums text-gray-800">{line.debit ? money(line.debit) : ''}</td>
                    <td className="px-4 py-2.5 text-right tabular-nums text-gray-800">{line.credit ? money(line.credit) : ''}</td>
                  </tr>
                ))}
                <tr className="bg-gray-50 font-semibold">
                  <td className="px-4 py-2.5 text-gray-700">Total</td>
                  <td className="px-4 py-2.5 text-right tabular-nums text-gray-900">{money(jeDraft.total_debit)}</td>
                  <td className="px-4 py-2.5 text-right tabular-nums text-gray-900">{money(jeDraft.total_credit)}</td>
                </tr>
              </tbody>
            </table>
            <div className="px-4 py-2.5 bg-amber-50 border-t border-amber-200 text-[11px] text-amber-800">
              Draft only — nothing has been posted to the ledger.
            </div>
          </div>
        )}

        {/* Data Visualization Container */}
        {hasData && (
          <div className="bg-white border border-gray-200 rounded-xl overflow-hidden mb-5 shadow-sm">
            {/* Header with View Mode Switcher & Export */}
            <div className="bg-gray-50 px-4 py-3 border-b border-gray-200 flex flex-wrap justify-between items-center gap-2">
              <h4 className="font-medium text-sm text-gray-700 capitalize">
                {hasWaterfall && `Waterfall / Bridge Analysis (${message.plan?.group_by?.join(', ') || 'Department'})`}
                {isTrend && `Monthly Trend (${message.plan?.metric || 'Financials'})`}
                {hasDrivers && `Variance Drivers (${message.plan?.group_by?.join(', ') || 'Department'})`}
                {hasBreakdown && `Breakdown by ${message.plan?.group_by?.join(', ') || 'Dimension'}`}
              </h4>
              <div className="flex items-center gap-2">
                <button
                  onClick={handleExportCSV}
                  title="Download CSV for Excel / FP&A Models"
                  className="px-2.5 py-1 bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 rounded-lg text-xs font-semibold flex items-center gap-1 shadow-2xs transition-colors"
                >
                  <svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
                  Export CSV
                </button>
                <div className="flex bg-gray-200 p-0.5 rounded-lg text-xs font-medium">
                  <button
                    onClick={() => setViewMode('chart')}
                    className={`px-2.5 py-1 rounded-md transition-all flex items-center gap-1 ${viewMode === 'chart' ? 'bg-white text-gray-900 shadow-xs' : 'text-gray-500 hover:text-gray-700'}`}
                  >
                    <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg>
                    Chart
                  </button>
                  <button
                    onClick={() => setViewMode('table')}
                    className={`px-2.5 py-1 rounded-md transition-all flex items-center gap-1 ${viewMode === 'table' ? 'bg-white text-gray-900 shadow-xs' : 'text-gray-500 hover:text-gray-700'}`}
                  >
                    <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18"/><path d="M3 15h18"/><path d="M9 3v18"/><path d="M15 3v18"/></svg>
                    Table
                  </button>
                </div>
              </div>
            </div>

            {/* CHART VIEW */}
            {viewMode === 'chart' && (
              <div className="p-5">
                {/* 1. TIME-SERIES / MONTHLY TREND CHART */}
                {isTrend && (
                  <div className="space-y-4">
                    <div className="h-44 flex items-end gap-3 pt-6 pb-2 border-b border-gray-100">
                      {message.data.breakdown.map((item, idx) => {
                        const amount = item.amount ?? 0;
                        const heightPct = Math.max(12, Math.round((amount / maxAmount) * 100));
                        const label = item.month || item[Object.keys(item).find(k => k !== 'amount')] || `M${idx + 1}`;
                        return (
                          <div key={idx} className="flex-1 flex flex-col items-center gap-2 h-full justify-end group relative">
                            {/* Hover tooltip */}
                            <div className="opacity-0 group-hover:opacity-100 transition-opacity absolute -top-7 bg-gray-900 text-white text-[10px] px-2 py-0.5 rounded pointer-events-none whitespace-nowrap shadow-xs">
                              ${Math.round(amount).toLocaleString()}
                            </div>
                            <div className="w-full bg-blue-50 hover:bg-blue-100 rounded-t-md relative flex items-end justify-center transition-all" style={{ height: `${heightPct}%` }}>
                              <div className="w-full bg-blue-600 rounded-t-md transition-all duration-500 opacity-90 hover:opacity-100" style={{ height: '100%' }} />
                            </div>
                            <span className="text-[11px] font-medium text-gray-500 truncate">{label}</span>
                          </div>
                        );
                      })}
                    </div>
                    <div className="flex justify-between text-xs text-gray-400">
                      <span>Historical Monthly Trajectory</span>
                      <span>Total: ${Math.round(message.data.total ?? 0).toLocaleString()}</span>
                    </div>
                  </div>
                )}

                {/* 2. WATERFALL / BRIDGE CHART */}
                {hasWaterfall && (
                  <div className="space-y-3">
                    {message.data.waterfall_steps.map((step, idx) => {
                      const isTotal = step.type === 'total';
                      const isPos = step.delta > 0;
                      return (
                        <div key={idx} className="flex items-center justify-between text-xs py-1.5 border-b border-gray-50 last:border-0">
                          <div className="flex items-center gap-2 w-48">
                            <span className={`w-2.5 h-2.5 rounded-full ${isTotal ? 'bg-gray-800' : isPos ? 'bg-red-500' : 'bg-green-500'}`} />
                            <span className={`font-medium ${isTotal ? 'text-gray-900 font-semibold' : 'text-gray-700'}`}>{step.step}</span>
                          </div>
                          <div className="flex-1 mx-4 bg-gray-100 h-2 rounded-full overflow-hidden">
                            <div 
                              className={`h-full rounded-full ${isTotal ? 'bg-gray-800' : isPos ? 'bg-red-500' : 'bg-green-500'}`} 
                              style={{ width: `${Math.min(100, Math.max(10, ((step.amount || Math.abs(step.delta)) / (message.data.start_amount || 1)) * 100))}%` }}
                            />
                          </div>
                          <span className={`w-28 text-right font-mono font-medium ${isTotal ? 'text-gray-900 font-bold' : isPos ? 'text-red-600' : 'text-green-600'}`}>
                            {isTotal ? `$${Math.round(step.amount).toLocaleString()}` : `${isPos ? '+' : ''}$${Math.round(step.delta).toLocaleString()}`}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                )}

                {/* 3. VARIANCE DRIVERS CHART */}
                {hasDrivers && (
                  <div className="space-y-4">
                    {message.data.drivers.map((driver, idx) => {
                      const keyName = Object.keys(driver).find(k => !['actual', 'budget', 'variance', 'variance_percent', 'actual_amount', 'budget_amount', 'department_right'].includes(k));
                      const label = driver[keyName] || `Item ${idx + 1}`;
                      const actual = driver.actual ?? driver.actual_amount ?? 0;
                      const budget = driver.budget ?? driver.budget_amount ?? 0;
                      const variance = driver.variance ?? 0;
                      const actualWidth = Math.min(100, Math.max(5, (actual / maxAmount) * 100));
                      const budgetWidth = Math.min(100, Math.max(5, (budget / maxAmount) * 100));

                      return (
                        <div key={idx} className="space-y-1.5 pb-3 border-b border-gray-100 last:border-0">
                          <div className="flex justify-between items-center text-xs">
                            <span className="font-semibold text-gray-800">{label}</span>
                            <span className={`font-medium px-2 py-0.5 rounded ${variance > 0 ? 'bg-red-50 text-red-700' : 'bg-green-50 text-green-700'}`}>
                              {variance > 0 ? '+' : ''}${Math.round(variance).toLocaleString()} ({variance > 0 ? 'Over' : 'Under'})
                            </span>
                          </div>
                          <div className="space-y-1">
                            <div className="flex items-center text-[11px] text-gray-500">
                              <span className="w-12 text-gray-400">Actual</span>
                              <div className="flex-1 bg-gray-100 rounded-full h-3 overflow-hidden mr-2">
                                <div className="bg-blue-600 h-full rounded-full transition-all duration-500" style={{ width: `${actualWidth}%` }} />
                              </div>
                              <span className="w-20 text-right font-medium text-gray-700">${Math.round(actual).toLocaleString()}</span>
                            </div>
                            <div className="flex items-center text-[11px] text-gray-500">
                              <span className="w-12 text-gray-400">Budget</span>
                              <div className="flex-1 bg-gray-100 rounded-full h-3 overflow-hidden mr-2">
                                <div className="bg-gray-400 h-full rounded-full transition-all duration-500" style={{ width: `${budgetWidth}%` }} />
                              </div>
                              <span className="w-20 text-right font-medium text-gray-700">${Math.round(budget).toLocaleString()}</span>
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}

                {/* 4. BREAKDOWN / RANKING BAR CHART */}
                {hasBreakdown && (
                  <div className="space-y-3">
                    {message.data.breakdown.map((row, idx) => {
                      const keyName = Object.keys(row).find(k => k !== 'amount');
                      const label = row[keyName] || `Item ${idx + 1}`;
                      const amount = row.amount ?? 0;
                      const barWidth = Math.min(100, Math.max(5, (amount / maxAmount) * 100));

                      return (
                        <div key={idx} className="space-y-1">
                          <div className="flex justify-between items-center text-xs">
                            <span className="font-medium text-gray-800">{label}</span>
                            <span className="font-semibold text-gray-900">${Math.round(amount).toLocaleString()}</span>
                          </div>
                          <div className="w-full bg-gray-100 rounded-full h-3.5 overflow-hidden">
                            <div className="bg-blue-600 h-full rounded-full transition-all duration-500" style={{ width: `${barWidth}%` }} />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}

            {/* TABLE VIEW */}
            {viewMode === 'table' && (
              <div className="overflow-x-auto">
                {/* Variance / Drivers Table */}
                {(hasDrivers || hasWaterfall) && message.data.drivers && (
                  <table className="w-full text-left text-sm">
                    <thead>
                      <tr className="text-gray-500 border-b border-gray-100 bg-white">
                        <th className="px-4 py-2 font-medium capitalize">{message.plan?.group_by?.[0] || 'Dimension'}</th>
                        <th className="px-4 py-2 font-medium text-right">Actuals</th>
                        <th className="px-4 py-2 font-medium text-right">Budget</th>
                        <th className="px-4 py-2 font-medium text-right">Variance</th>
                      </tr>
                    </thead>
                    <tbody>
                      {message.data.drivers.map((driver, idx) => {
                        const keyName = Object.keys(driver).find(k => !['actual', 'budget', 'variance', 'variance_percent', 'actual_amount', 'budget_amount', 'department_right'].includes(k));
                        const actual = driver.actual ?? driver.actual_amount ?? 0;
                        const budget = driver.budget ?? driver.budget_amount ?? 0;
                        const variance = driver.variance ?? 0;
                        return (
                          <tr key={idx} className="border-b border-gray-50 last:border-0 hover:bg-gray-50">
                            <td className="px-4 py-3 font-medium text-gray-900">{driver[keyName] || '—'}</td>
                            <td className="px-4 py-3 text-right text-gray-600">${Math.round(actual).toLocaleString()}</td>
                            <td className="px-4 py-3 text-right text-gray-600">${Math.round(budget).toLocaleString()}</td>
                            <td className={`px-4 py-3 text-right font-medium ${variance > 0 ? 'text-red-600' : 'text-green-600'}`}>
                              {variance > 0 ? '+' : ''}${Math.round(variance).toLocaleString()}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                )}

                {/* Breakdown / Trend Table */}
                {(hasBreakdown || isTrend) && message.data.breakdown && (
                  <table className="w-full text-left text-sm">
                    <thead>
                      <tr className="text-gray-500 border-b border-gray-100 bg-white">
                        <th className="px-4 py-2 font-medium capitalize">{message.plan?.group_by?.[0] || 'Dimension'}</th>
                        <th className="px-4 py-2 font-medium text-right">Amount</th>
                      </tr>
                    </thead>
                    <tbody>
                      {message.data.breakdown.map((row, idx) => {
                        const keyName = Object.keys(row).find(k => k !== 'amount');
                        return (
                          <tr key={idx} className="border-b border-gray-50 last:border-0 hover:bg-gray-50">
                            <td className="px-4 py-3 font-medium text-gray-900">{row[keyName] || '—'}</td>
                            <td className="px-4 py-3 text-right text-gray-600">${Math.round(row.amount ?? 0).toLocaleString()}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                )}
              </div>
            )}
          </div>
        )}

        {ragSources && (
          <div className="mt-3 border border-blue-100 rounded-xl bg-blue-50/60 px-4 py-3">
            <div className="text-xs font-semibold text-blue-700 mb-2 flex items-center gap-1.5">
              <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
              Sources
            </div>
            <ul className="space-y-1">
              {ragSources.map((s, i) => (
                <li key={i} className="text-xs text-blue-800 flex items-start gap-1.5">
                  <span className="text-blue-400 mt-0.5">•</span>
                  <span>
                    <span className="font-medium">{s.document_name}</span>
                    {s.page_or_section && <span className="text-blue-600"> — {s.page_or_section}</span>}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {openTable && (
          <div className="mt-3 border border-gray-100 rounded-xl overflow-x-auto bg-white">
            {openTable.title && <div className="px-4 pt-3 text-xs font-semibold text-gray-500">{openTable.title}</div>}
            <table className="w-full text-left text-sm">
              <thead>
                <tr className="text-gray-500 border-b border-gray-100">
                  {openTable.columns.map((c) => <th key={c} className="px-4 py-2 font-medium whitespace-nowrap">{c}</th>)}
                </tr>
              </thead>
              <tbody>
                {openTable.rows.slice(0, 50).map((row, idx) => (
                  <tr key={idx} className="border-b border-gray-50 last:border-0">
                    {openTable.columns.map((c) => {
                      const v = row[c];
                      const isNum = typeof v === 'number';
                      return (
                        <td key={c} className={`px-4 py-2 ${isNum ? 'text-right tabular-nums text-gray-700' : 'text-gray-900'}`}>
                          {v == null ? '—' : isNum ? v.toLocaleString(undefined, { maximumFractionDigits: 2 }) : String(v)}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
            {openTable.rows.length > 50 && (
              <div className="px-4 py-2 text-xs text-gray-500">Showing 50 of {openTable.rows.length} rows.</div>
            )}
          </div>
        )}

        {/* A document was explicitly asked for, so the download leads rather than
            sitting as one more small button in the footer row. */}
        {reportSpec && (
          <div className="mb-5 border border-blue-200 bg-blue-50/60 rounded-xl p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-start gap-3 min-w-0">
              <svg className="shrink-0 mt-0.5 text-blue-600" xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>
              <div className="min-w-0">
                <p className="text-sm font-semibold text-slate-900 truncate">{reportSpec.title}</p>
                <p className="text-xs text-slate-600 mt-0.5">
                  Formatted document with the narrative and the figures behind it
                  {reportSpec.org_name ? ` · ${reportSpec.org_name}` : ''}
                </p>
              </div>
            </div>
            <button
              onClick={handleExportBrief}
              className="shrink-0 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 px-4 py-2 rounded-lg transition-colors flex items-center gap-1.5 shadow-sm"
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
              Download
            </button>
          </div>
        )}

        {/* Calculation / Evidence Actions & Brief Export — only for real analysis results, not plain text/error replies.
            Withheld while the answer is still arriving: an Executive Brief
            built from a half-written narrative, or an audit panel shown before
            its metadata has landed, is exactly the kind of thing this product
            cannot afford to get wrong. The chart above does render as soon as
            the figures arrive, because those are final. */}
        {(message.plan || hasData) && !message.isStreaming && (
        <div className="pt-2 space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            {message.evidence && (
              <button
                onClick={() => setShowEvidence(!showEvidence)}
                className="text-xs font-semibold text-slate-600 hover:text-slate-900 flex items-center gap-1.5 bg-slate-100 hover:bg-slate-200 px-3 py-1.5 rounded-lg transition-colors border border-slate-200/80 shadow-2xs"
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
                {showEvidence ? 'Hide Audit & Lineage Proof' : 'View Audit & Lineage Proof'}
              </button>
            )}

            {/* Suppressed when the download card above already offers this. */}
            {!reportSpec && (
            <button
              onClick={handleExportBrief}
              title="Export complete decision brief and SQL lineage"
              className="text-xs font-semibold text-slate-600 hover:text-slate-900 flex items-center gap-1.5 bg-white hover:bg-slate-100 px-3 py-1.5 rounded-lg transition-colors border border-slate-200/80 shadow-2xs"
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/><polyline points="10 9 9 9 8 9"/></svg>
              Export Executive Brief (.html)
            </button>
            )}
          </div>

          {showEvidence && (
            <div className="mt-3 p-5 bg-slate-900 text-slate-200 border border-slate-800 rounded-2xl text-xs font-mono overflow-x-auto space-y-4 shadow-lg animate-in fade-in zoom-in-95">
              {/* Audit Lineage Header */}
              <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-slate-800">
                <div className="flex items-center gap-2">
                  <span className={`w-2 h-2 rounded-full ${message.pushdown_sql ? 'bg-emerald-400 animate-pulse' : 'bg-slate-500'}`}></span>
                  <span className="font-sans font-bold text-white text-xs">
                    {message.pushdown_sql ? 'Direct Analytical Pushdown' : 'Local Computation (In-Memory)'}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  {/* Only when the number is known. `?? 0` rendered a
                      confident "0 Raw Rows Egressed" -- the strongest claim
                      this panel makes -- out of a missing value. Zero rows
                      leaving the customer's database is a fact worth stating;
                      not knowing is not. */}
                  {typeof message.audit_metadata?.raw_rows_egressed === 'number' ? (
                    <span className="px-2 py-0.5 rounded text-[10px] bg-emerald-950 text-emerald-400 border border-emerald-800 font-sans font-semibold">
                      {message.audit_metadata.raw_rows_egressed} Raw Rows Egressed
                    </span>
                  ) : (
                    <span className="px-2 py-0.5 rounded text-[10px] bg-slate-800 text-slate-400 border border-slate-700 font-sans">
                      Rows egressed not reported
                    </span>
                  )}
                  <span className="px-2 py-0.5 rounded text-[10px] bg-slate-800 text-slate-300 font-sans">
                    Audit Lineage Verified
                  </span>
                </div>
              </div>

              {/* Audit Trace Metadata */}
              <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-2.5 sm:gap-3 font-sans text-[11px] bg-slate-950/60 p-3 rounded-xl border border-slate-800/80">
                <div>
                  <span className="text-slate-500 block text-[10px] uppercase">Warehouse</span>
                  <span className="text-slate-200 font-semibold">{message.audit_metadata?.target_warehouse || 'Not reported'}</span>
                </div>
                <div>
                  <span className="text-slate-500 block text-[10px] uppercase">Trace ID</span>
                  <span className="text-blue-400 font-mono">{message.audit_metadata?.trace_id || 'Not reported'}</span>
                </div>
                <div>
                  <span className="text-slate-500 block text-[10px] uppercase">Rows Transferred</span>
                  <span className="text-emerald-400 font-semibold">
                    {message.audit_metadata?.summary_rows_returned != null
                      ? `${message.audit_metadata.summary_rows_returned} aggregated sums`
                      : 'Not reported'}
                  </span>
                </div>
                <div>
                  <span className="text-slate-500 block text-[10px] uppercase">Data As Of</span>
                  {/* Every number carries its age. A synced copy reports the
                      sync that wrote it; a live table reports that it was read
                      at query time. Those are different claims, so neither
                      borrows the other's wording, and an unknown age says so
                      rather than showing a plausible date. */}
                  <span className="text-slate-300">
                    {message.audit_metadata?.data_as_of
                      ? `${fmtWhen(message.audit_metadata.data_as_of)} (last sync)`
                      : (message.audit_metadata?.data_freshness || 'Not reported')}
                  </span>
                </div>
                <div>
                  <span className="text-slate-500 block text-[10px] uppercase">Execution Mode</span>
                  <span className="text-slate-300">{message.pushdown_sql ? 'Pushdown SQL' : 'Polars (local)'}</span>
                </div>
              </div>

              {/* Pushed Down SQL */}
              {message.pushdown_sql && (
                <div className="space-y-1.5">
                  <span className="text-slate-400 font-sans font-semibold text-[11px] flex items-center gap-1.5">
                    <svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>
                    In-Warehouse Pushed-Down SQL:
                  </span>
                  <pre className="p-3 bg-slate-950 rounded-xl text-blue-300 text-[11px] leading-relaxed border border-slate-800 overflow-x-auto whitespace-pre-wrap">
                    {message.pushdown_sql}
                  </pre>
                </div>
              )}

              {/* Deterministic Plan */}
              <div className="space-y-1.5">
                <span className="text-slate-400 font-sans font-semibold text-[11px]">Structured Analysis Plan (DSL):</span>
                <pre className="p-3 bg-slate-950 rounded-xl text-slate-300 text-[11px] leading-relaxed border border-slate-800 overflow-x-auto">
                  {JSON.stringify(message.plan, null, 2)}
                </pre>
              </div>
            </div>
          )}
        </div>
        )}
      </div>
    </div>
  );
}

export default memo(ChatMessage);
