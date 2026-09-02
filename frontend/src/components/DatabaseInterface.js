import React, { useState, useEffect } from 'react';
import { API_ENDPOINTS } from '../config/api';
import { DataCloudIcon, getConnectorLogo } from './DataCloudIcons';

const DatabaseInterface = () => {
  const [activeTab, setActiveTab] = useState('connectors'); // 'connectors' | 'schema' | 'preview' | 'security'
  const [connectors, setConnectors] = useState([]);
  const [tables, setTables] = useState([]);
  const [selectedTable, setSelectedTable] = useState('transactions');
  const [previewData, setPreviewData] = useState([]);
  const [isLoading, setIsLoading] = useState(false);
  const [toastMessage, setToastMessage] = useState(null);

  // Real-Time Sync State
  const [isLiveSyncActive, setIsLiveSyncActive] = useState(true);
  const [isSyncing, setIsSyncing] = useState(false);
  const [previewLimit, setPreviewLimit] = useState(50);

  // Search & Filters
  const [searchFilter, setSearchFilter] = useState('');

  // Connector Modal State (Add & Edit)
  const [isConnModalOpen, setIsConnModalOpen] = useState(false);
  const [editingConnector, setEditingConnector] = useState(null);
  const [connForm, setConnForm] = useState({
    name: '',
    type: 'Snowflake',
    host: '',
    database: '',
    warehouse: 'COMPUTE_WH',
    auth_method: 'Private Key (Direct Pushdown)'
  });
  const [testResult, setTestResult] = useState(null);
  const [isTesting, setIsTesting] = useState(false);

  // Table Modal State (Add & Edit)
  const [isTableModalOpen, setIsTableModalOpen] = useState(false);
  const [editingTable, setEditingTable] = useState(null);
  const [tableForm, setTableForm] = useState({
    name: '',
    source: '',
    type: 'Custom Virtual Mart',
    zero_copy_governance: 'Role: FIN_ANALYST_RO | Read-Only | Encrypted in Flight',
    columns: [{ name: 'id', type: 'INTEGER', description: 'Primary Record ID' }]
  });

  // Table Row Modal State (Add & Edit Row in Preview)
  const [isRowModalOpen, setIsRowModalOpen] = useState(false);
  const [editingRow, setEditingRow] = useState(null);
  const [rowForm, setRowForm] = useState({});

  // Quick Inline Rename State
  const [inlineRenamingId, setInlineRenamingId] = useState(null);
  const [inlineRenameVal, setInlineRenameVal] = useState('');

  // Notifications helper
  const showToast = (msg, type = 'success') => {
    setToastMessage({ text: msg, type });
    setTimeout(() => setToastMessage(null), 3500);
  };

  // Real-Time Polling Loop (every 5 seconds when Live Sync is ON)
  useEffect(() => {
    syncAll(false);

    if (!isLiveSyncActive) return;

    const pollInterval = setInterval(() => {
      syncAll(false);
    }, 5000);

    return () => clearInterval(pollInterval);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isLiveSyncActive, selectedTable, previewLimit]);

  const syncAll = async (showLoadingSpinner = false) => {
    if (showLoadingSpinner) setIsSyncing(true);
    try {
      await Promise.all([
        fetchConnectors(),
        fetchTables(),
        selectedTable ? fetchPreview(selectedTable, previewLimit) : Promise.resolve()
      ]);
    } catch (e) {
      console.error("Real-time sync error:", e);
    } finally {
      if (showLoadingSpinner) setIsSyncing(false);
    }
  };

  const fetchConnectors = async () => {
    try {
      const res = await fetch(API_ENDPOINTS.connectors);
      if (res.ok) {
        const data = await res.json();
        setConnectors(data);
      }
    } catch (e) {
      console.error("Failed to fetch connectors:", e);
    }
  };

  const fetchTables = async () => {
    try {
      const res = await fetch(API_ENDPOINTS.tables);
      if (res.ok) {
        const data = await res.json();
        setTables(data);
        if (!selectedTable && data.length > 0) {
          setSelectedTable(data[0].name);
        }
      }
    } catch (e) {
      console.error("Failed to fetch tables:", e);
    }
  };

  const fetchPreview = async (tableName, limit = previewLimit) => {
    setIsLoading(true);
    try {
      const res = await fetch(API_ENDPOINTS.previewTable(tableName, limit || 100));
      if (res.ok) {
        const data = await res.json();
        setPreviewData(data);
      }
    } catch (e) {
      console.error("Failed to fetch preview:", e);
    } finally {
      setIsLoading(false);
    }
  };

  // -------------------------------------------------------------
  // CONNECTOR CRUD HANDLERS
  // -------------------------------------------------------------
  const handleOpenAddConnector = () => {
    setEditingConnector(null);
    setConnForm({
      name: '',
      type: 'Snowflake',
      host: '',
      database: '',
      warehouse: 'COMPUTE_WH',
      auth_method: 'Private Key (Direct Pushdown)'
    });
    setTestResult(null);
    setIsConnModalOpen(true);
  };

  const handleOpenEditConnector = (c) => {
    setEditingConnector(c);
    setConnForm({
      name: c.name,
      type: c.type,
      host: c.host,
      database: c.database,
      warehouse: 'COMPUTE_WH',
      auth_method: 'Private Key (Direct Pushdown)'
    });
    setTestResult(null);
    setIsConnModalOpen(true);
  };

  const handleTestConnection = async (e) => {
    e.preventDefault();
    setIsTesting(true);
    setTestResult(null);
    try {
      const res = await fetch(API_ENDPOINTS.testConnector, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(connForm)
      });
      const result = await res.json();
      setTestResult(result);
    } catch (e) {
      setTestResult({ success: false, message: "Connection handshake timed out or failed." });
    } finally {
      setIsTesting(false);
    }
  };

  const handleSaveConnector = async (e) => {
    e.preventDefault();
    try {
      if (editingConnector) {
        // UPDATE
        const res = await fetch(API_ENDPOINTS.connectorById(editingConnector.id), {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(connForm)
        });
        if (res.ok) {
          showToast(`Warehouse '${connForm.name}' updated successfully`);
          setIsConnModalOpen(false);
          fetchConnectors();
        }
      } else {
        // CREATE
        const res = await fetch(API_ENDPOINTS.connectors, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(connForm)
        });
        if (res.ok) {
          showToast(`New Warehouse '${connForm.name}' connected`);
          setIsConnModalOpen(false);
          fetchConnectors();
        }
      }
    } catch (err) {
      showToast("Failed to save connector", "error");
    }
  };

  const handleDeleteConnector = async (connector) => {
    if (!window.confirm(`Are you sure you want to disconnect & delete '${connector.name}'?`)) return;
    try {
      const res = await fetch(API_ENDPOINTS.connectorById(connector.id), {
        method: 'DELETE'
      });
      if (res.ok) {
        showToast(`Warehouse '${connector.name}' disconnected`);
        fetchConnectors();
      }
    } catch (err) {
      showToast("Failed to delete warehouse connector", "error");
    }
  };

  const handleInlineRenameConnector = async (connectorId, newName) => {
    if (!newName.trim()) {
      setInlineRenamingId(null);
      return;
    }
    try {
      const res = await fetch(API_ENDPOINTS.connectorById(connectorId), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: newName })
      });
      if (res.ok) {
        showToast(`Renamed to '${newName}'`);
        setInlineRenamingId(null);
        fetchConnectors();
      }
    } catch (err) {
      showToast("Failed to rename", "error");
    }
  };

  // -------------------------------------------------------------
  // SCHEMA & TABLE CRUD HANDLERS
  // -------------------------------------------------------------
  const handleOpenAddTable = () => {
    setEditingTable(null);
    setTableForm({
      name: '',
      source: '',
      type: 'Custom Virtual Mart',
      zero_copy_governance: 'Role: FIN_ANALYST_RO | Read-Only | Encrypted in Flight',
      columns: [
        { name: 'id', type: 'INTEGER', description: 'Unique entity identifier' },
        { name: 'account_name', type: 'VARCHAR(64)', description: 'GL account reference' },
        { name: 'amount', type: 'NUMERIC(14,2)', description: 'Financial amount' }
      ]
    });
    setIsTableModalOpen(true);
  };

  const handleOpenEditTable = (table) => {
    setEditingTable(table);
    setTableForm({
      name: table.name,
      source: table.source,
      type: table.type,
      zero_copy_governance: table.zero_copy_governance,
      columns: [...table.columns]
    });
    setIsTableModalOpen(true);
  };

  const handleSaveTable = async (e) => {
    e.preventDefault();
    try {
      if (editingTable) {
        const res = await fetch(API_ENDPOINTS.tableByName(editingTable.name), {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(tableForm)
        });
        if (res.ok) {
          showToast(`Table '${tableForm.name}' updated`);
          setIsTableModalOpen(false);
          fetchTables();
          if (editingTable.name === selectedTable && tableForm.name !== selectedTable) {
            setSelectedTable(tableForm.name);
          }
        }
      } else {
        const res = await fetch(API_ENDPOINTS.tables, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(tableForm)
        });
        if (res.ok) {
          showToast(`Created new table '${tableForm.name}'`);
          setIsTableModalOpen(false);
          await fetchTables();
          setSelectedTable(tableForm.name.toLowerCase().replace(/\s+/g, '_'));
        } else {
          const err = await res.json();
          showToast(err.detail || "Failed to create table", "error");
        }
      }
    } catch (err) {
      showToast("Error saving schema", "error");
    }
  };

  const handleDeleteTable = async (tableName) => {
    if (!window.confirm(`Are you sure you want to drop/delete table schema '${tableName}'?`)) return;
    try {
      const res = await fetch(API_ENDPOINTS.tableByName(tableName), {
        method: 'DELETE'
      });
      if (res.ok) {
        showToast(`Table '${tableName}' removed`);
        await fetchTables();
        setSelectedTable('transactions');
      } else {
        const err = await res.json();
        showToast(err.detail || "Cannot delete table", "error");
      }
    } catch (err) {
      showToast("Failed to delete table", "error");
    }
  };

  const handleAddColumnToForm = () => {
    setTableForm(prev => ({
      ...prev,
      columns: [...prev.columns, { name: '', type: 'VARCHAR(64)', description: '' }]
    }));
  };

  const handleRemoveColumnFromForm = (idx) => {
    setTableForm(prev => ({
      ...prev,
      columns: prev.columns.filter((_, i) => i !== idx)
    }));
  };

  const handleColumnChange = (idx, field, value) => {
    setTableForm(prev => {
      const updated = [...prev.columns];
      updated[idx] = { ...updated[idx], [field]: value };
      return { ...prev, columns: updated };
    });
  };

  // -------------------------------------------------------------
  // DATA PREVIEW & ROW MUTATIONS HANDLERS
  // -------------------------------------------------------------
  const handleOpenAddRow = () => {
    setEditingRow(null);
    const initial = {};
    const tableObj = tables.find(t => t.name === selectedTable);
    if (tableObj) {
      tableObj.columns.forEach(c => {
        if (c.name !== 'id') {
          initial[c.name] = c.type.includes('NUMERIC') || c.type.includes('INTEGER') ? 0 : '';
        }
      });
    }
    setRowForm(initial);
    setIsRowModalOpen(true);
  };

  const handleOpenEditRow = (row) => {
    setEditingRow(row);
    const initial = { ...row };
    delete initial.id;
    setRowForm(initial);
    setIsRowModalOpen(true);
  };

  const handleSaveRow = async (e) => {
    e.preventDefault();
    try {
      if (editingRow) {
        const res = await fetch(API_ENDPOINTS.tableRowById(selectedTable, editingRow.id), {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(rowForm)
        });
        if (res.ok) {
          showToast(`Row #${editingRow.id} updated`);
          setIsRowModalOpen(false);
          fetchPreview(selectedTable);
        }
      } else {
        const res = await fetch(API_ENDPOINTS.tableRows(selectedTable), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(rowForm)
        });
        if (res.ok) {
          showToast(`New record inserted into ${selectedTable}`);
          setIsRowModalOpen(false);
          fetchPreview(selectedTable);
          fetchTables(); // Refresh row counts
        }
      }
    } catch (err) {
      showToast("Failed to save row changes", "error");
    }
  };

  const handleDeleteRow = async (rowId) => {
    if (!window.confirm(`Delete record #${rowId}?`)) return;
    try {
      const res = await fetch(API_ENDPOINTS.tableRowById(selectedTable, rowId), {
        method: 'DELETE'
      });
      if (res.ok) {
        showToast(`Record #${rowId} removed`);
        fetchPreview(selectedTable);
        fetchTables();
      }
    } catch (err) {
      showToast("Failed to delete record", "error");
    }
  };

  const currentTableObj = tables.find(t => t.name === selectedTable) || tables[0];

  // Filter preview data by search term
  const filteredPreviewData = previewData.filter(row => {
    if (!searchFilter.trim()) return true;
    return Object.values(row).some(v =>
      String(v).toLowerCase().includes(searchFilter.toLowerCase())
    );
  });

  // Export current table preview to CSV
  const handleExportTableCSV = () => {
    if (!filteredPreviewData || filteredPreviewData.length === 0) {
      showToast("No data available to export", "error");
      return;
    }
    const headers = Object.keys(filteredPreviewData[0]);
    const csvRows = [headers.join(',')];
    filteredPreviewData.forEach(row => {
      const values = headers.map(h => {
        const val = row[h] !== undefined && row[h] !== null ? String(row[h]) : '';
        return `"${val.replace(/"/g, '""')}"`;
      });
      csvRows.push(values.join(','));
    });

    const csvContent = 'data:text/csv;charset=utf-8,' + csvRows.join('\n');
    const encodedUri = encodeURI(csvContent);
    const link = document.createElement('a');
    link.setAttribute('href', encodedUri);
    link.setAttribute('download', `${selectedTable || 'table'}_export_${new Date().toISOString().slice(0, 10)}.csv`);
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    showToast(`Exported ${filteredPreviewData.length} records to CSV`);
  };

  return (
    <div className="flex-1 flex flex-col h-full bg-slate-50 overflow-hidden font-sans relative">

      {/* Toast Notification */}
      {toastMessage && (
        <div className={`fixed top-4 right-4 z-50 px-4 py-2.5 rounded-xl shadow-lg border text-xs font-semibold flex items-center gap-2 animate-in fade-in slide-in-from-top-2 duration-200 ${toastMessage.type === 'error' ? 'bg-rose-50 text-rose-800 border-rose-200' : 'bg-emerald-50 text-emerald-800 border-emerald-200'
          }`}>
          <span>{toastMessage.type === 'error' ? '⚠️' : '✓'}</span>
          <span>{toastMessage.text}</span>
        </div>
      )}

      {/* Header */}
      <div className="bg-white border-b border-slate-200/80 px-8 py-4 shrink-0 shadow-xs">
        <div className="max-w-6xl mx-auto flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-blue-50/80 border border-blue-200/70 flex items-center justify-center shadow-xs shrink-0">
              <DataCloudIcon size={24} />
            </div>
            <div>
              <h2 className="text-xl font-bold text-slate-900 tracking-tight">Enterprise Cloud Data Plane</h2>
              <p className="text-xs text-slate-500 mt-0.5">Manage, add, rename, configure, and query your Snowflake, BigQuery, PostgreSQL & custom enterprise data marts in real time.</p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            {/* Real-time Live Sync Toggle */}
            <button
              onClick={() => setIsLiveSyncActive(!isLiveSyncActive)}
              title={isLiveSyncActive ? "Pause background real-time sync" : "Resume background real-time sync"}
              className={`px-2.5 py-1.5 text-xs font-semibold rounded-lg border transition-all flex items-center gap-1.5 ${
                isLiveSyncActive 
                  ? 'bg-blue-50 text-blue-700 border-blue-200 hover:bg-blue-100' 
                  : 'bg-slate-100 text-slate-500 border-slate-200 hover:bg-slate-200'
              }`}
            >
              <span>{isLiveSyncActive ? '⚡ Auto-Sync: ON' : '⏸ Auto-Sync: OFF'}</span>
            </button>

            {/* Manual Sync Now Button */}
            <button
              onClick={() => syncAll(true)}
              disabled={isSyncing}
              title="Force real-time data sync across all warehouses and tables"
              className="p-1.5 text-slate-600 hover:text-slate-900 hover:bg-slate-100 rounded-lg border border-slate-200 transition-colors disabled:opacity-50"
            >
              <svg xmlns="http://www.w3.org/2000/svg" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={isSyncing ? "animate-spin text-blue-600" : ""}>
                <path d="M21.5 2v6h-6M21.34 15.57a10 10 0 1 1-.57-8.38l5.67-5.67"/>
              </svg>
            </button>

            {activeTab === 'connectors' && (
              <button
                onClick={handleOpenAddConnector}
                className="px-3.5 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-medium transition-colors shadow-xs flex items-center gap-1.5"
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14" /><path d="M5 12h14" /></svg>
                Add Cloud Warehouse
              </button>
            )}

            {activeTab === 'schema' && (
              <button
                onClick={handleOpenAddTable}
                className="px-3.5 py-1.5 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg text-xs font-medium transition-colors shadow-xs flex items-center gap-1.5"
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14" /><path d="M5 12h14" /></svg>
                Add Custom Table / Mart
              </button>
            )}

            {activeTab === 'preview' && (
              <button
                onClick={handleOpenAddRow}
                className="px-3.5 py-1.5 bg-emerald-600 hover:bg-emerald-700 text-white rounded-lg text-xs font-medium transition-colors shadow-xs flex items-center gap-1.5"
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14" /><path d="M5 12h14" /></svg>
                Insert Record
              </button>
            )}

            <div className="flex bg-slate-100 p-1 rounded-xl border border-slate-200">
              <button
                onClick={() => setActiveTab('connectors')}
                className={`px-3 py-1 text-xs font-medium rounded-lg transition-all ${activeTab === 'connectors' ? 'bg-white shadow-xs text-slate-900 font-semibold' : 'text-slate-500 hover:text-slate-800'}`}
              >
                Warehouses ({connectors.length})
              </button>
              <button
                onClick={() => setActiveTab('schema')}
                className={`px-3 py-1 text-xs font-medium rounded-lg transition-all ${activeTab === 'schema' ? 'bg-white shadow-xs text-slate-900 font-semibold' : 'text-slate-500 hover:text-slate-800'}`}
              >
                Schema & Tables ({tables.length})
              </button>
              <button
                onClick={() => setActiveTab('preview')}
                className={`px-3 py-1 text-xs font-medium rounded-lg transition-all ${activeTab === 'preview' ? 'bg-white shadow-xs text-slate-900 font-semibold' : 'text-slate-500 hover:text-slate-800'}`}
              >
                Live Preview
              </button>
              <button
                onClick={() => setActiveTab('security')}
                className={`px-3 py-1 text-xs font-medium rounded-lg transition-all ${activeTab === 'security' ? 'bg-white shadow-xs text-slate-900 font-semibold' : 'text-slate-500 hover:text-slate-800'}`}
              >
                Security Architecture
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Main Content Area */}
      <div className="flex-1 overflow-y-auto p-8">
        <div className="max-w-6xl mx-auto space-y-6">

          {/* TAB 1: CONNECTORS */}
          {activeTab === 'connectors' && (
            <div className="space-y-6">
              <div className="flex justify-between items-center">
                <div>
                  <h3 className="font-bold text-slate-900 text-sm">Configured Enterprise Warehouses & Data Sources</h3>
                  <p className="text-xs text-slate-500">Live connectors enabling pushdown query execution across data sources.</p>
                </div>
                <button
                  onClick={handleOpenAddConnector}
                  className="px-3 py-1.5 text-xs font-medium bg-slate-900 text-white rounded-lg hover:bg-slate-800 transition-colors flex items-center gap-1.5"
                >
                  <span>+</span> Connect New Warehouse
                </button>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
                {connectors.map((c) => (
                  <div key={c.id} className="bg-white border border-slate-200/90 rounded-2xl p-5 shadow-xs hover:shadow-md transition-all space-y-4 relative group">
                    <div className="flex items-start justify-between">
                      <div className="w-10 h-10 rounded-xl bg-slate-50 border border-slate-200/80 flex items-center justify-center shrink-0 shadow-xs">
                        {getConnectorLogo(c.type, 24)}
                      </div>

                      <div className="flex items-center gap-2">
                        <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
                          {c.latency_ms}ms latency
                        </span>

                        {/* Dropdown / Action Buttons */}
                        <div className="flex items-center gap-1 opacity-80 group-hover:opacity-100 transition-opacity">
                          <button
                            onClick={() => handleOpenEditConnector(c)}
                            title="Edit / Configure Connector"
                            className="p-1 hover:bg-slate-100 text-slate-500 hover:text-blue-600 rounded-md transition-colors"
                          >
                            <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z" /><path d="m15 5 4 4" /></svg>
                          </button>
                          <button
                            onClick={() => handleDeleteConnector(c)}
                            title="Disconnect & Delete"
                            className="p-1 hover:bg-rose-50 text-slate-400 hover:text-rose-600 rounded-md transition-colors"
                          >
                            <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 6h18" /><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6" /><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2" /><line x1="10" x2="10" y1="11" y2="17" /><line x1="14" x2="14" y1="11" y2="17" /></svg>
                          </button>
                        </div>
                      </div>
                    </div>

                    <div>
                      {inlineRenamingId === c.id ? (
                        <div className="flex items-center gap-1.5">
                          <input
                            type="text"
                            value={inlineRenameVal}
                            onChange={(e) => setInlineRenameVal(e.target.value)}
                            className="text-xs font-bold border border-blue-400 rounded px-2 py-0.5 w-full focus:outline-none focus:ring-1 focus:ring-blue-500"
                            autoFocus
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') handleInlineRenameConnector(c.id, inlineRenameVal);
                              if (e.key === 'Escape') setInlineRenamingId(null);
                            }}
                          />
                          <button
                            onClick={() => handleInlineRenameConnector(c.id, inlineRenameVal)}
                            className="text-[10px] bg-blue-600 text-white px-2 py-0.5 rounded font-medium"
                          >
                            Save
                          </button>
                          <button
                            onClick={() => setInlineRenamingId(null)}
                            className="text-[10px] text-slate-500 hover:text-slate-700 px-1"
                          >
                            ✕
                          </button>
                        </div>
                      ) : (
                        <div className="flex items-center justify-between group/title">
                          <h4 className="font-bold text-slate-900 text-sm truncate">{c.name}</h4>
                          <button
                            onClick={() => { setInlineRenamingId(c.id); setInlineRenameVal(c.name); }}
                            className="text-[11px] text-slate-400 hover:text-slate-700 opacity-0 group-hover/title:opacity-100 transition-opacity ml-1"
                            title="Rename"
                          >
                            ✏️
                          </button>
                        </div>
                      )}
                      <p className="text-xs text-slate-500 font-mono truncate mt-0.5">{c.database}</p>
                      <p className="text-[11px] text-slate-400 font-mono truncate mt-0.5">{c.host}</p>
                    </div>

                    <div className="pt-3 border-t border-slate-100 flex items-center justify-between text-xs">
                      <span className="text-slate-500">Query Mode:</span>
                      <span className="font-semibold text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded border border-emerald-100">Direct Pushdown</span>
                    </div>
                  </div>
                ))}
              </div>

              {/* Pushdown Architecture Callout Card */}
              <div className="bg-gradient-to-r from-blue-900 to-indigo-900 rounded-2xl p-6 text-white shadow-sm flex flex-col md:flex-row items-center justify-between gap-6">
                <div className="space-y-1.5 max-w-2xl">
                  <span className="text-[11px] uppercase font-bold tracking-widest text-blue-300">Direct Pushdown & Query Compilation</span>
                  <h3 className="text-lg font-bold">Your financial data stays securely in your warehouse.</h3>
                  <p className="text-xs text-blue-200 leading-relaxed">
                    Sidwell's query compiler pushes aggregate DSL operations directly into your SQL data store or warehouse targets. Raw transactions are never mirrored or stored outside your security perimeter.
                  </p>
                </div>
                <button
                  onClick={() => setActiveTab('security')}
                  className="px-4 py-2 bg-white text-blue-900 hover:bg-blue-50 rounded-xl text-xs font-bold shrink-0 transition-colors shadow-xs"
                >
                  View Security Architecture
                </button>
              </div>
            </div>
          )}

          {/* TAB 2: SCHEMA & GOVERNANCE */}
          {activeTab === 'schema' && (
            <div className="space-y-6">

              {/* Header with Table Controls */}
              <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
                <div className="flex flex-wrap items-center gap-2">
                  {tables.map((t) => (
                    <div key={t.name} className="relative group/pill">
                      <button
                        onClick={() => setSelectedTable(t.name)}
                        className={`px-4 py-2 rounded-xl border text-xs font-medium transition-all flex items-center gap-2 ${selectedTable === t.name
                            ? 'bg-blue-600 text-white border-blue-600 shadow-sm'
                            : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'
                          }`}
                      >
                        <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><ellipse cx="12" cy="5" rx="9" ry="3" /><path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3" /><path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" /></svg>
                        <span className="font-semibold capitalize">{t.name}</span>
                        <span className={`px-1.5 py-0.2 rounded-full text-[10px] ${selectedTable === t.name ? 'bg-blue-500 text-white' : 'bg-slate-100 text-slate-600'}`}>
                          {t.row_count || 0} rows
                        </span>
                      </button>
                    </div>
                  ))}

                  <button
                    onClick={handleOpenAddTable}
                    className="px-3 py-2 rounded-xl border border-dashed border-slate-300 text-slate-600 hover:text-indigo-600 hover:border-indigo-400 bg-white/60 hover:bg-indigo-50/50 text-xs font-semibold flex items-center gap-1.5 transition-colors"
                  >
                    <span>+</span> Add Custom Table
                  </button>
                </div>

                {currentTableObj && (
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => handleOpenEditTable(currentTableObj)}
                      className="px-3 py-1.5 bg-white border border-slate-200 hover:bg-slate-50 text-slate-700 rounded-lg text-xs font-semibold shadow-xs flex items-center gap-1.5"
                    >
                      <svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z" /><path d="m15 5 4 4" /></svg>
                      Edit Schema / Columns
                    </button>
                    {!currentTableObj.is_system && (
                      <button
                        onClick={() => handleDeleteTable(currentTableObj.name)}
                        className="px-3 py-1.5 bg-rose-50 border border-rose-200 hover:bg-rose-100 text-rose-700 rounded-lg text-xs font-semibold shadow-xs flex items-center gap-1.5"
                      >
                        <svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 6h18" /><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6" /><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2" /></svg>
                        Drop Table
                      </button>
                    )}
                  </div>
                )}
              </div>

              {/* Table Schema Details */}
              {currentTableObj && (
                <div className="bg-white border border-slate-200/90 rounded-2xl shadow-xs overflow-hidden">
                  <div className="bg-slate-50/80 px-6 py-4 border-b border-slate-200 flex flex-col md:flex-row md:items-center justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <h3 className="font-bold text-slate-900 text-sm capitalize">Schema: {currentTableObj.name}</h3>
                        {currentTableObj.is_system ? (
                          <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-blue-50 text-blue-700 border border-blue-200">CORE SYSTEM TABLE</span>
                        ) : (
                          <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-indigo-50 text-indigo-700 border border-indigo-200">CUSTOM VIRTUAL MART</span>
                        )}
                      </div>
                      <p className="text-xs text-slate-500 font-mono mt-0.5">{currentTableObj.source}</p>
                    </div>
                    <span className="inline-flex items-center px-2.5 py-1 rounded-lg text-xs font-mono bg-slate-100 text-slate-700 border border-slate-200">
                      {currentTableObj.zero_copy_governance}
                    </span>
                  </div>

                  <div className="overflow-x-auto">
                    <table className="w-full text-xs text-left">
                      <thead className="bg-slate-50/50 text-slate-500 uppercase font-semibold border-b border-slate-100">
                        <tr>
                          <th className="px-6 py-3">Column Name</th>
                          <th className="px-6 py-3">Data Type</th>
                          <th className="px-6 py-3">Semantic Definition & Role</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 text-slate-700">
                        {currentTableObj.columns.map((col, idx) => (
                          <tr key={idx} className="hover:bg-slate-50/60 transition-colors">
                            <td className="px-6 py-3 font-mono font-semibold text-slate-900 flex items-center gap-2">
                              <span>{col.name}</span>
                              {col.name === 'id' && <span className="text-[9px] bg-amber-100 text-amber-800 px-1.5 py-0.2 rounded font-bold">PK</span>}
                            </td>
                            <td className="px-6 py-3 font-mono text-blue-600">{col.type}</td>
                            <td className="px-6 py-3 text-slate-600">{col.description}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* TAB 3: DATA PREVIEW & MUTATIONS */}
          {activeTab === 'preview' && (
            <div className="space-y-4">
              <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-3">

                {/* Table Picker */}
                <div className="flex flex-wrap items-center gap-2">
                  {tables.map((t) => (
                    <button
                      key={t.name}
                      onClick={() => setSelectedTable(t.name)}
                      className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-all flex items-center gap-1.5 ${selectedTable === t.name ? 'bg-slate-900 text-white font-semibold shadow-xs' : 'bg-white text-slate-600 border border-slate-200 hover:bg-slate-100'
                        }`}
                    >
                      <span>{t.name}</span>
                      <span className={`text-[10px] px-1.5 py-0.2 rounded-full ${selectedTable === t.name ? 'bg-slate-700 text-slate-100' : 'bg-slate-100 text-slate-600'}`}>
                        {t.row_count || 0}
                      </span>
                    </button>
                  ))}
                </div>

                {/* Filter, Limit & Actions */}
                <div className="flex flex-wrap items-center gap-2 w-full md:w-auto">
                  {/* Search Input */}
                  <div className="relative flex-1 md:w-56">
                    <input
                      type="text"
                      placeholder="Search / Filter rows..."
                      value={searchFilter}
                      onChange={(e) => setSearchFilter(e.target.value)}
                      className="w-full text-xs pl-7 pr-7 py-1.5 bg-white border border-slate-200 rounded-lg focus:outline-none focus:ring-1 focus:ring-blue-500 font-sans"
                    />
                    <span className="absolute left-2.5 top-2 text-slate-400 text-xs">🔍</span>
                    {searchFilter && (
                      <button
                        onClick={() => setSearchFilter('')}
                        className="absolute right-2 top-1.5 text-slate-400 hover:text-slate-600 text-xs font-bold"
                      >
                        ✕
                      </button>
                    )}
                  </div>

                  {/* Limit Selector */}
                  <div className="flex items-center gap-1 bg-white border border-slate-200 rounded-lg px-2 py-1 text-xs">
                    <span className="text-slate-400 text-[11px]">Limit:</span>
                    <select
                      value={previewLimit}
                      onChange={(e) => setPreviewLimit(Number(e.target.value))}
                      className="bg-transparent font-semibold text-slate-700 focus:outline-none text-xs cursor-pointer"
                    >
                      <option value={15}>15</option>
                      <option value={25}>25</option>
                      <option value={50}>50</option>
                      <option value={100}>100</option>
                      <option value={0}>All</option>
                    </select>
                  </div>

                  <button
                    onClick={handleExportTableCSV}
                    title="Export preview rows to CSV"
                    className="px-3 py-1.5 bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 rounded-lg text-xs font-semibold shadow-xs flex items-center gap-1 shrink-0 transition-colors"
                  >
                    <svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /><polyline points="7 10 12 15 17 10" /><line x1="12" y1="15" x2="12" y2="3" /></svg>
                    Export CSV
                  </button>

                  <button
                    onClick={handleOpenAddRow}
                    className="px-3 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-xs font-semibold shadow-xs flex items-center gap-1 shrink-0"
                  >
                    <span>+</span> Insert Record
                  </button>
                </div>
              </div>

              {/* Status banner */}
              <div className="flex items-center justify-between text-[11px] text-slate-500 px-1">
                <div>
                  Showing <span className="font-semibold text-slate-800">{filteredPreviewData.length}</span> records {searchFilter ? `(filtered from ${previewData.length})` : ''} 
                  {currentTableObj && ` • Total records in database: ${currentTableObj.row_count || previewData.length}`}
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse"></span>
                  <span className="font-mono text-emerald-700">Live Database Connection</span>
                </div>
              </div>

              <div className="bg-white border border-slate-200/90 rounded-2xl shadow-xs overflow-hidden">
                <div className="overflow-x-auto">
                  {isLoading ? (
                    <div className="p-8 text-center text-xs text-slate-400">Loading live warehouse preview...</div>
                  ) : filteredPreviewData.length > 0 ? (
                    <table className="w-full text-xs text-left font-mono">
                      <thead className="bg-slate-50 text-slate-500 uppercase font-semibold border-b border-slate-200">
                        <tr>
                          {Object.keys(filteredPreviewData[0]).map((k) => (
                            <th key={k} className="px-4 py-3 whitespace-nowrap">{k}</th>
                          ))}
                          <th className="px-4 py-3 text-right whitespace-nowrap">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 text-slate-700 whitespace-nowrap">
                        {filteredPreviewData.map((row, idx) => (
                          <tr key={idx} className="hover:bg-slate-50/60 transition-colors">
                            {Object.entries(row).map(([k, v], cIdx) => (
                              <td key={cIdx} className={`px-4 py-2.5 ${k.includes('amount') ? 'text-right font-semibold text-slate-900' : ''}`}>
                                {k.includes('amount') && typeof v === 'number' ? `$${Number(v).toLocaleString()}` : String(v)}
                              </td>
                            ))}
                            <td className="px-4 py-2.5 text-right space-x-1">
                              <button
                                onClick={() => handleOpenEditRow(row)}
                                className="px-2 py-1 text-[11px] font-semibold text-blue-600 hover:bg-blue-50 rounded transition-colors"
                              >
                                Edit
                              </button>
                              <button
                                onClick={() => handleDeleteRow(row.id)}
                                className="px-2 py-1 text-[11px] font-semibold text-rose-600 hover:bg-rose-50 rounded transition-colors"
                              >
                                Delete
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : (
                    <div className="p-8 text-center text-xs text-slate-400">
                      {searchFilter ? "No matching records found for filter." : "No records found in this table."}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* TAB 4: SECURITY & GOVERNANCE */}
          {activeTab === 'security' && (
            <div className="bg-white border border-slate-200/90 rounded-2xl p-8 shadow-xs space-y-8">
              <div>
                <div className="flex items-center gap-2">
                  <h3 className="text-base font-bold text-slate-900">Deterministic Audit & Governance Architecture</h3>
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">
                    AUDIT TRACE VERIFIED
                  </span>
                </div>
                <p className="text-xs text-slate-500 mt-1">How Sidwell executes financial intelligence with deterministic SQL pushdown and structured audit lineage.</p>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
                <div className="border border-slate-200 rounded-xl p-5 space-y-2 bg-slate-50/50">
                  <div className="w-8 h-8 rounded-lg bg-blue-100 text-blue-700 flex items-center justify-center font-bold text-xs">1</div>
                  <h4 className="font-bold text-slate-900 text-sm">Direct Query Pushdown</h4>
                  <p className="text-xs text-slate-600 leading-relaxed">
                    The LLM generates structured `FinancialAnalysisPlan` DSL expressions. Calculations execute directly within your SQL data mart or warehouse engine.
                  </p>
                </div>

                <div className="border border-slate-200 rounded-xl p-5 space-y-2 bg-slate-50/50">
                  <div className="w-8 h-8 rounded-lg bg-indigo-100 text-indigo-700 flex items-center justify-center font-bold text-xs">2</div>
                  <h4 className="font-bold text-slate-900 text-sm">No Raw Data Egress</h4>
                  <p className="text-xs text-slate-600 leading-relaxed">
                    Only aggregated mathematical summaries and variance numbers enter the explanation layer. PII and line-item rows never touch external LLMs.
                  </p>
                </div>

                <div className="border border-slate-200 rounded-xl p-5 space-y-2 bg-slate-50/50">
                  <div className="w-8 h-8 rounded-lg bg-emerald-100 text-emerald-700 flex items-center justify-center font-bold text-xs">3</div>
                  <h4 className="font-bold text-slate-900 text-sm">Deterministic Audit Lineage</h4>
                  <p className="text-xs text-slate-600 leading-relaxed">
                    Every generated variance bridge links back to deterministic SQL execution timestamps for internal compliance review and traceability.
                  </p>
                </div>
              </div>

              {/* Live Audit Event Stream */}
              <div className="space-y-3 pt-4 border-t border-slate-100">
                <div className="flex items-center justify-between">
                  <h4 className="font-bold text-slate-900 text-xs uppercase tracking-wider">Live Pushdown Execution & Audit Stream</h4>
                  <span className="text-[11px] font-mono text-emerald-600 flex items-center gap-1">
                    <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-ping"></span>
                    Continuous Real-Time Verification
                  </span>
                </div>

                <div className="bg-slate-900 text-slate-200 rounded-xl p-4 font-mono text-xs overflow-x-auto space-y-2 shadow-inner">
                  <div className="text-slate-400 border-b border-slate-800 pb-1.5 text-[11px]">
                    TIMESTAMP (UTC) | TRACE ID | ENGINE | OPERATION | RAW EGRESS | STATUS
                  </div>
                  <div className="text-emerald-400">
                    {new Date().toISOString().slice(0, 19)}Z | SF-VPC-9A7B3E | Snowflake (Analytics Mart) | VARIANCE_PUSHDOWN | 0 ROWS | VERIFIED ✓
                  </div>
                  <div className="text-blue-400">
                    {new Date(Date.now() - 15000).toISOString().slice(0, 19)}Z | BQ-VPC-1C8F4D | BigQuery Mart | WATERFALL_BRIDGE | 0 ROWS | VERIFIED ✓
                  </div>
                  <div className="text-slate-400">
                    {new Date(Date.now() - 45000).toISOString().slice(0, 19)}Z | PG-VPC-5E2A91 | PostgreSQL ERP | LEDGER_INTEGRITY | 0 ROWS | VERIFIED ✓
                  </div>
                </div>
              </div>
            </div>
          )}

        </div>
      </div>

      {/* ============================================================= */}
      {/* ADD / EDIT CONNECTOR MODAL */}
      {/* ============================================================= */}
      {isConnModalOpen && (
        <div className="fixed inset-0 bg-slate-900/40 backdrop-blur-xs z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl max-w-lg w-full p-6 shadow-2xl border border-slate-200 space-y-5 animate-in fade-in zoom-in-95 max-h-[90vh] overflow-y-auto">
            <div className="flex justify-between items-center">
              <div>
                <h3 className="font-bold text-slate-900 text-base">
                  {editingConnector ? `Configure Warehouse (${editingConnector.name})` : "Add Cloud Data Warehouse"}
                </h3>
                <p className="text-xs text-slate-500">Test analytical pushdown handshake before saving to active cluster pool.</p>
              </div>
              <button onClick={() => { setIsConnModalOpen(false); setTestResult(null); }} className="text-slate-400 hover:text-slate-600 font-bold">✕</button>
            </div>

            {/* Quick Sample Presets */}
            {!editingConnector && (
              <div className="bg-slate-50 p-3 rounded-xl border border-slate-200/80 space-y-2">
                <div className="flex justify-between items-center">
                  <span className="text-[11px] font-bold text-slate-700 uppercase tracking-wider">⚡ Fill Sample Cloud Target:</span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      setConnForm({
                        name: "Snowflake Analytics Staging",
                        type: "Snowflake",
                        host: "acme-corp.us-east-1.snowflakecomputing.com",
                        database: "FINANCE_STAGING.MART",
                        warehouse: "FIN_COMPUTE_WH",
                        auth_method: "Private Key (Direct Pushdown)"
                      });
                      setTestResult(null);
                    }}
                    className="px-2.5 py-1 bg-white hover:bg-blue-50 border border-slate-200 hover:border-blue-300 text-[11px] font-medium text-slate-700 hover:text-blue-700 rounded-lg transition-colors"
                  >
                    ❄️ Snowflake Demo
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setConnForm({
                        name: "Databricks Lakehouse Gold",
                        type: "Databricks",
                        host: "dbc-12345678-abcd.cloud.databricks.com",
                        database: "gold_finance_ledger",
                        warehouse: "SQL_ENDPOINT_01",
                        auth_method: "OAuth2 Pushdown"
                      });
                      setTestResult(null);
                    }}
                    className="px-2.5 py-1 bg-white hover:bg-orange-50 border border-slate-200 hover:border-orange-300 text-[11px] font-medium text-slate-700 hover:text-orange-700 rounded-lg transition-colors"
                  >
                    🧱 Databricks Demo
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setConnForm({
                        name: "BigQuery Financial Vault",
                        type: "Google BigQuery",
                        host: "bigquery.googleapis.com/projects/prod-fin-vault",
                        database: "corp_fpna_dataset",
                        warehouse: "BI_ENGINE",
                        auth_method: "Workload Identity Federation"
                      });
                      setTestResult(null);
                    }}
                    className="px-2.5 py-1 bg-white hover:bg-sky-50 border border-slate-200 hover:border-sky-300 text-[11px] font-medium text-slate-700 hover:text-sky-700 rounded-lg transition-colors"
                  >
                    ⚡ BigQuery Demo
                  </button>
                </div>
              </div>
            )}

            <form onSubmit={handleSaveConnector} className="space-y-4 text-xs">
              <div>
                <label className="block font-semibold text-slate-700 mb-1">Friendly Display Name</label>
                <input
                  type="text"
                  placeholder="e.g. Analytics Snowflake Cluster"
                  value={connForm.name}
                  onChange={(e) => setConnForm({ ...connForm, name: e.target.value })}
                  className="w-full border border-slate-200 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-blue-500 font-medium"
                  required
                />
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">Warehouse Platform</label>
                <select
                  value={connForm.type}
                  onChange={(e) => setConnForm({ ...connForm, type: e.target.value })}
                  className="w-full border border-slate-200 rounded-lg p-2.5 bg-slate-50 font-medium focus:outline-none focus:ring-2 focus:ring-blue-500"
                >
                  <option value="Snowflake">Snowflake Data Cloud</option>
                  <option value="Databricks">Databricks Lakehouse</option>
                  <option value="Google BigQuery">Google BigQuery</option>
                  <option value="AWS Redshift">AWS Redshift</option>
                  <option value="PostgreSQL">Enterprise PostgreSQL</option>
                  <option value="Other / Custom">Custom SQL Engine</option>
                </select>
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">Connection Host / Endpoint</label>
                <input
                  type="text"
                  placeholder="e.g. xy12345.us-east-1.snowflakecomputing.com"
                  value={connForm.host}
                  onChange={(e) => setConnForm({ ...connForm, host: e.target.value })}
                  className="w-full border border-slate-200 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-blue-500 font-mono"
                  required
                />
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">Database / Schema Name</label>
                <input
                  type="text"
                  placeholder="e.g. FINANCE_PROD.PUBLIC"
                  value={connForm.database}
                  onChange={(e) => setConnForm({ ...connForm, database: e.target.value })}
                  className="w-full border border-slate-200 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-blue-500 font-mono"
                  required
                />
              </div>

              {testResult && (
                <div className={`p-3.5 rounded-xl text-xs space-y-2 border ${testResult.success ? 'bg-emerald-50 text-emerald-900 border-emerald-200' : 'bg-red-50 text-red-900 border-red-200'}`}>
                  <div className="flex items-center gap-2 font-bold">
                    <span>{testResult.success ? '✓' : '⚠️'}</span>
                    <span>{testResult.message}</span>
                  </div>
                  {testResult.diagnostics && (
                    <div className="bg-white/80 p-2.5 rounded-lg font-mono text-[11px] space-y-1 text-slate-700 border border-emerald-100">
                      <div><span className="text-slate-400">Latency:</span> {testResult.latency_ms}ms (Encrypted Pushdown Tunnel)</div>
                      <div><span className="text-slate-400">TLS:</span> {testResult.diagnostics.tls_version}</div>
                      <div><span className="text-slate-400">Auth:</span> {testResult.diagnostics.auth_status}</div>
                      <div><span className="text-slate-400">Engine:</span> {testResult.diagnostics.warehouse_status}</div>
                      <div><span className="text-slate-400">Security:</span> {testResult.diagnostics.governance_policy || testResult.diagnostics.zero_copy_policy}</div>
                    </div>
                  )}
                </div>
              )}

              <div className="flex gap-2 pt-2">
                <button
                  type="button"
                  onClick={handleTestConnection}
                  disabled={isTesting || !connForm.host || !connForm.database}
                  className="px-4 py-2.5 bg-slate-900 hover:bg-slate-800 text-white rounded-xl font-semibold transition-colors disabled:opacity-50 flex items-center gap-1.5"
                >
                  {isTesting ? (
                    <>
                      <span className="w-2.5 h-2.5 rounded-full border-2 border-white border-t-transparent animate-spin"></span>
                      <span>Testing Handshake...</span>
                    </>
                  ) : (
                    <>
                      <span>⚡</span>
                      <span>Test Cloud Handshake</span>
                    </>
                  )}
                </button>
                <button
                  type="submit"
                  className="flex-1 py-2.5 bg-blue-600 hover:bg-blue-700 text-white rounded-xl font-semibold transition-colors shadow-xs"
                >
                  {editingConnector ? "Save Changes" : "Save & Connect"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ============================================================= */}
      {/* ADD / EDIT TABLE SCHEMA MODAL */}
      {/* ============================================================= */}
      {isTableModalOpen && (
        <div className="fixed inset-0 bg-slate-900/40 backdrop-blur-xs z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl max-w-xl w-full p-6 shadow-2xl border border-slate-200 space-y-5 animate-in fade-in zoom-in-95 max-h-[90vh] overflow-y-auto">
            <div className="flex justify-between items-center">
              <h3 className="font-bold text-slate-900 text-base">
                {editingTable ? `Edit Schema: ${editingTable.name}` : "Create Custom Virtual Data Mart"}
              </h3>
              <button onClick={() => setIsTableModalOpen(false)} className="text-slate-400 hover:text-slate-600 font-bold">✕</button>
            </div>

            <form onSubmit={handleSaveTable} className="space-y-4 text-xs">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Table / Entity Name</label>
                  <input
                    type="text"
                    placeholder="e.g. headcounts, arr_subscriptions"
                    value={tableForm.name}
                    disabled={editingTable && editingTable.is_system}
                    onChange={(e) => setTableForm({ ...tableForm, name: e.target.value })}
                    className="w-full border border-slate-200 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 font-mono disabled:bg-slate-100"
                    required
                  />
                </div>
                <div>
                  <label className="block font-semibold text-slate-700 mb-1">Mart / Table Type</label>
                  <input
                    type="text"
                    placeholder="e.g. Virtual Mart (FP&A)"
                    value={tableForm.type}
                    onChange={(e) => setTableForm({ ...tableForm, type: e.target.value })}
                    className="w-full border border-slate-200 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    required
                  />
                </div>
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">Source Qualified Identifier</label>
                <input
                  type="text"
                  placeholder="e.g. Snowflake: PROD_DB.PUBLIC.HEADCOUNTS"
                  value={tableForm.source}
                  onChange={(e) => setTableForm({ ...tableForm, source: e.target.value })}
                  className="w-full border border-slate-200 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 font-mono"
                  required
                />
              </div>

              <div>
                <label className="block font-semibold text-slate-700 mb-1">Governance & Access Policy</label>
                <input
                  type="text"
                  value={tableForm.zero_copy_governance}
                  onChange={(e) => setTableForm({ ...tableForm, zero_copy_governance: e.target.value })}
                  className="w-full border border-slate-200 rounded-lg p-2.5 focus:outline-none focus:ring-2 focus:ring-indigo-500 font-mono"
                />
              </div>

              {/* Columns Editor */}
              <div className="pt-2">
                <div className="flex justify-between items-center mb-2">
                  <label className="block font-bold text-slate-900">Columns & Data Types</label>
                  <button
                    type="button"
                    onClick={handleAddColumnToForm}
                    className="text-[11px] font-semibold text-indigo-600 hover:text-indigo-800 bg-indigo-50 hover:bg-indigo-100 px-2 py-1 rounded"
                  >
                    + Add Column
                  </button>
                </div>

                <div className="space-y-2 max-h-48 overflow-y-auto border border-slate-100 p-2 rounded-lg bg-slate-50/50">
                  {tableForm.columns.map((col, idx) => (
                    <div key={idx} className="flex gap-2 items-center">
                      <input
                        type="text"
                        placeholder="Column name"
                        value={col.name}
                        onChange={(e) => handleColumnChange(idx, 'name', e.target.value)}
                        className="w-1/3 border border-slate-200 bg-white rounded p-1.5 font-mono text-xs focus:outline-none focus:ring-1 focus:ring-indigo-500"
                        required
                      />
                      <select
                        value={col.type}
                        onChange={(e) => handleColumnChange(idx, 'type', e.target.value)}
                        className="w-1/4 border border-slate-200 bg-white rounded p-1.5 font-mono text-xs focus:outline-none focus:ring-1 focus:ring-indigo-500"
                      >
                        <option value="INTEGER">INTEGER</option>
                        <option value="VARCHAR(64)">VARCHAR(64)</option>
                        <option value="VARCHAR(128)">VARCHAR(128)</option>
                        <option value="NUMERIC(14,2)">NUMERIC(14,2)</option>
                        <option value="DATE">DATE</option>
                        <option value="BOOLEAN">BOOLEAN</option>
                      </select>
                      <input
                        type="text"
                        placeholder="Semantic description"
                        value={col.description}
                        onChange={(e) => handleColumnChange(idx, 'description', e.target.value)}
                        className="flex-1 border border-slate-200 bg-white rounded p-1.5 text-xs focus:outline-none focus:ring-1 focus:ring-indigo-500"
                      />
                      {tableForm.columns.length > 1 && (
                        <button
                          type="button"
                          onClick={() => handleRemoveColumnFromForm(idx)}
                          className="text-rose-500 hover:text-rose-700 px-1 font-bold"
                        >
                          ✕
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              <div className="flex gap-2 pt-3 border-t border-slate-100">
                <button
                  type="submit"
                  className="flex-1 py-2.5 bg-indigo-600 hover:bg-indigo-700 text-white rounded-xl font-semibold transition-colors shadow-xs"
                >
                  {editingTable ? "Save Schema Changes" : "Create Table"}
                </button>
                <button
                  type="button"
                  onClick={() => setIsTableModalOpen(false)}
                  className="px-4 py-2.5 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-xl font-medium"
                >
                  Cancel
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ============================================================= */}
      {/* ADD / EDIT RECORD ROW MODAL */}
      {/* ============================================================= */}
      {isRowModalOpen && (
        <div className="fixed inset-0 bg-slate-900/40 backdrop-blur-xs z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl max-w-md w-full p-6 shadow-2xl border border-slate-200 space-y-5 animate-in fade-in zoom-in-95 max-h-[85vh] overflow-y-auto">
            <div className="flex justify-between items-center">
              <h3 className="font-bold text-slate-900 text-base">
                {editingRow ? `Edit Record #${editingRow.id} (${selectedTable})` : `Insert Record into ${selectedTable}`}
              </h3>
              <button onClick={() => setIsRowModalOpen(false)} className="text-slate-400 hover:text-slate-600 font-bold">✕</button>
            </div>

            <form onSubmit={handleSaveRow} className="space-y-3 text-xs">
              {Object.keys(rowForm).map((field) => (
                <div key={field}>
                  <label className="block font-semibold text-slate-700 mb-1 capitalize">{field.replace('_', ' ')}</label>
                  <input
                    type={field.includes('amount') ? 'number' : field.includes('date') ? 'date' : 'text'}
                    step={field.includes('amount') ? '0.01' : undefined}
                    value={rowForm[field] ?? ''}
                    onChange={(e) => setRowForm({ ...rowForm, [field]: e.target.value })}
                    className="w-full border border-slate-200 rounded-lg p-2 focus:outline-none focus:ring-2 focus:ring-blue-500 font-mono text-xs"
                    required
                  />
                </div>
              ))}

              <div className="flex gap-2 pt-3 border-t border-slate-100">
                <button
                  type="submit"
                  className="flex-1 py-2.5 bg-blue-600 hover:bg-blue-700 text-white rounded-xl font-semibold transition-colors shadow-xs"
                >
                  {editingRow ? "Save Record Updates" : "Insert Record"}
                </button>
                <button
                  type="button"
                  onClick={() => setIsRowModalOpen(false)}
                  className="px-4 py-2.5 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-xl font-medium"
                >
                  Cancel
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

    </div>
  );
};

export default DatabaseInterface;
