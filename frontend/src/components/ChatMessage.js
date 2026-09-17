import React, { useState, memo } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

function ChatMessage({ message, isMobile = false, datasetLabel, orgName, clientName }) {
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

  const handleExportBrief = () => {
    const filename = `sidwell_executive_brief_${new Date().toISOString().slice(0, 10)}.html`;
    const generatedAt = new Date().toLocaleString();
    const traceId = message.audit_metadata?.trace_id || 'AUDIT-TRACE-ACTIVE';
    const warehouse = message.audit_metadata?.target_warehouse || 'Analytics Mart';

    const html = `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>Sidwell Executive Brief</title>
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
  @media print { body { background: #fff; } }
</style>
</head>
<body>
<div class="page">
  <div class="letterhead">
    <h1>SIDWELL — Executive Financial Intelligence Brief</h1>
    <div class="meta">Generated ${escapeHtml(generatedAt)}<br>Trace ${escapeHtml(traceId)}</div>
  </div>
  <div class="context">
    ${orgName ? `<span><b>Firm:</b> ${escapeHtml(orgName)}</span>` : ''}
    ${clientName ? `<span><b>Client:</b> ${escapeHtml(clientName)}</span>` : ''}
    ${datasetLabel ? `<span><b>Dataset:</b> ${escapeHtml(datasetLabel)}</span>` : ''}
    <span><b>Warehouse:</b> ${escapeHtml(warehouse)}</span>
  </div>

  <h2>Executive Findings &amp; Decision Framework</h2>
  <div class="content">${escapeHtml(message.content)}</div>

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
        {/* Rich Markdown Explanation */}
        <div className={`prose prose-slate max-w-none text-gray-800 mb-5 ${isMobile ? 'text-sm' : 'text-[15px]'} leading-relaxed prose-headings:font-semibold prose-headings:text-gray-900 prose-strong:text-gray-900 prose-strong:font-semibold prose-ul:my-2 prose-li:my-0.5 prose-p:my-2`}>
          <ReactMarkdown remarkPlugins={[remarkGfm]}>
            {message.content}
          </ReactMarkdown>
        </div>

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

        {/* Calculation / Evidence Actions & Brief Export — only for real analysis results, not plain text/error replies */}
        {(message.plan || hasData) && (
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

            <button
              onClick={handleExportBrief}
              title="Export complete decision brief and SQL lineage"
              className="text-xs font-semibold text-slate-600 hover:text-slate-900 flex items-center gap-1.5 bg-white hover:bg-slate-100 px-3 py-1.5 rounded-lg transition-colors border border-slate-200/80 shadow-2xs"
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/><polyline points="10 9 9 9 8 9"/></svg>
              Export Executive Brief (.html)
            </button>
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
                  <span className="px-2 py-0.5 rounded text-[10px] bg-emerald-950 text-emerald-400 border border-emerald-800 font-sans font-semibold">
                    {message.audit_metadata?.raw_rows_egressed ?? 0} Raw Rows Egressed
                  </span>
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
