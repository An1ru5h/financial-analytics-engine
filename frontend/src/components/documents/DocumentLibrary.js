import React, { useState, useEffect, useRef } from 'react';
import { API_ENDPOINTS, apiFetch, apiUpload } from '../../config/api';

const SOURCE_TYPE_LABELS = {
  board_paper: 'Board Paper',
  audit: 'Audit Report',
  invoice: 'Invoice',
  contract: 'Contract',
  chart_of_accounts: 'Chart of Accounts',
  policy: 'Policy / Glossary',
  other: 'Other',
};

const FILE_ICON = (
  <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
    <polyline points="14 2 14 8 20 8" />
  </svg>
);

function formatDate(iso) {
  if (!iso) return '';
  try { return new Date(iso).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }); }
  catch { return iso; }
}

export default function DocumentLibrary() {
  const [docs, setDocs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState(null);
  const [sourceType, setSourceType] = useState('other');
  const [deleteId, setDeleteId] = useState(null);
  const fileRef = useRef();

  const load = async () => {
    try {
      const rows = await apiFetch(API_ENDPOINTS.documents);
      setDocs(rows || []);
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);

  const handleUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('source_type', sourceType);
      await apiUpload(API_ENDPOINTS.documents, fd);
      await load();
    } catch (err) {
      setError(err.message || 'Upload failed.');
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const handleDelete = async (id) => {
    try {
      await apiFetch(API_ENDPOINTS.documentById(id), { method: 'DELETE' });
      setDocs((prev) => prev.filter((d) => d.id !== id));
    } catch (err) {
      setError(err.message || 'Delete failed.');
    } finally {
      setDeleteId(null);
    }
  };

  return (
    <div className="flex flex-col h-full bg-slate-50">
      {/* Header */}
      <div className="bg-white border-b border-slate-200 px-6 py-4 flex items-center justify-between shrink-0">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">Document Library</h1>
          <p className="text-sm text-slate-500 mt-0.5">
            Upload board papers, audit reports, contracts and policies. Ask Sidwell will cite them when answering questions.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <select
            value={sourceType}
            onChange={(e) => setSourceType(e.target.value)}
            className="text-sm border border-slate-200 rounded-lg px-3 py-1.5 text-slate-700 bg-white focus:outline-none focus:ring-2 focus:ring-blue-500"
          >
            {Object.entries(SOURCE_TYPE_LABELS).map(([k, v]) => (
              <option key={k} value={k}>{v}</option>
            ))}
          </select>
          <label className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium cursor-pointer transition
            ${uploading ? 'bg-slate-100 text-slate-400 cursor-not-allowed' : 'bg-blue-600 text-white hover:bg-blue-700'}`}>
            <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none"
              stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 5v14" /><path d="M5 12h14" />
            </svg>
            {uploading ? 'Ingesting…' : 'Upload document'}
            <input
              ref={fileRef}
              type="file"
              accept=".pdf,.docx,.xlsx,.xls,.csv,.txt,.md"
              className="hidden"
              disabled={uploading}
              onChange={handleUpload}
            />
          </label>
        </div>
      </div>

      {/* Error */}
      {error && (
        <div className="mx-6 mt-4 px-4 py-3 rounded-lg bg-red-50 border border-red-200 text-sm text-red-700 flex items-center justify-between">
          <span>{error}</span>
          <button onClick={() => setError(null)} className="text-red-400 hover:text-red-600 ml-4">✕</button>
        </div>
      )}

      {/* Content */}
      <div className="flex-1 overflow-y-auto px-6 py-5">
        {loading ? (
          <div className="text-sm text-slate-400 text-center mt-20">Loading…</div>
        ) : docs.length === 0 ? (
          <div className="text-center mt-20">
            <div className="w-12 h-12 mx-auto mb-4 rounded-full bg-slate-100 flex items-center justify-center text-slate-400">
              {FILE_ICON}
            </div>
            <p className="text-sm font-medium text-slate-600">No documents yet</p>
            <p className="text-xs text-slate-400 mt-1">
              Upload a board paper, audit report or contract — Ask Sidwell will cite it in answers.
            </p>
          </div>
        ) : (
          <div className="space-y-2">
            {docs.map((doc) => (
              <div key={doc.id}
                className="bg-white border border-slate-200 rounded-xl px-4 py-3 flex items-center gap-4">
                <div className="text-slate-400 shrink-0">{FILE_ICON}</div>
                <div className="flex-1 min-w-0">
                  <div className="text-sm font-medium text-slate-900 truncate">{doc.name}</div>
                  <div className="text-xs text-slate-400 mt-0.5 flex items-center gap-2">
                    <span className="uppercase font-semibold text-slate-500">{doc.file_type}</span>
                    <span>·</span>
                    <span>{SOURCE_TYPE_LABELS[doc.source_type] || doc.source_type}</span>
                    <span>·</span>
                    <span>{doc.chunk_count} passages indexed</span>
                    <span>·</span>
                    <span>{formatDate(doc.created_at)}</span>
                  </div>
                </div>
                {deleteId === doc.id ? (
                  <div className="flex items-center gap-2 shrink-0">
                    <span className="text-xs text-slate-500">Delete?</span>
                    <button onClick={() => handleDelete(doc.id)}
                      className="text-xs px-2 py-1 rounded bg-red-50 text-red-600 hover:bg-red-100 font-medium">
                      Yes
                    </button>
                    <button onClick={() => setDeleteId(null)}
                      className="text-xs px-2 py-1 rounded bg-slate-100 text-slate-600 hover:bg-slate-200">
                      No
                    </button>
                  </div>
                ) : (
                  <button onClick={() => setDeleteId(doc.id)}
                    className="text-slate-300 hover:text-red-400 transition shrink-0 p-1">
                    <svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none"
                      stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                      <polyline points="3 6 5 6 21 6" />
                      <path d="M19 6l-1 14H6L5 6" />
                      <path d="M10 11v6M14 11v6" />
                      <path d="M9 6V4h6v2" />
                    </svg>
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
