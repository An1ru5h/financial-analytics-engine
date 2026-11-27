// Centralized API configuration for Sidwell Frontend
// In production with Firebase Hosting rewrites or in local development with proxy,
// relative URLs (/api/...) are routed seamlessly to the FastAPI backend.

import { getIdToken } from '../firebase';

const API_BASE_URL = process.env.REACT_APP_API_BASE_URL || (process.env.NODE_ENV === 'production' ? 'https://sidwell-backend.onrender.com' : 'http://localhost:8000');

export const API_ENDPOINTS = {
  chat: `${API_BASE_URL}/api/chat/message`,
  chatStream: `${API_BASE_URL}/api/chat/stream`,
  history: `${API_BASE_URL}/api/chat/history`,
  conversations: `${API_BASE_URL}/api/chat/conversations`,
  conversationById: (id) => `${API_BASE_URL}/api/chat/conversations/${id}`,

  connectors: `${API_BASE_URL}/api/connectors`,
  sources: `${API_BASE_URL}/api/sources`,
  testSource: `${API_BASE_URL}/api/sources/test`,
  sourceById: (id) => `${API_BASE_URL}/api/sources/${id}`,
  sourceTest: (id) => `${API_BASE_URL}/api/sources/${id}/test`,
  sourceTables: (id) => `${API_BASE_URL}/api/sources/${id}/tables`,
  sourceSchedule: (id) => `${API_BASE_URL}/api/sources/${id}/schedule`,
  sourceSync: (id) => `${API_BASE_URL}/api/sources/${id}/sync`,
  sourceWriteEnable: (id) => `${API_BASE_URL}/api/sources/${id}/write-enable`,

  quickbooksConnect: `${API_BASE_URL}/api/sources/quickbooks/connect`,
  xeroConnect: `${API_BASE_URL}/api/sources/xero/connect`,

  activity: `${API_BASE_URL}/api/activity`,
  workflows: `${API_BASE_URL}/api/workflows`,

  workbenchUpload: `${API_BASE_URL}/api/workbench/upload`,
  workbenchProfile: (id) => `${API_BASE_URL}/api/workbench/datasets/${id}/profile`,
  workbenchSuggestJoins: `${API_BASE_URL}/api/workbench/suggest-joins`,
  workbenchPreview: `${API_BASE_URL}/api/workbench/preview`,
  workbenchExport: `${API_BASE_URL}/api/workbench/export`,
  recipes: `${API_BASE_URL}/api/workbench/recipes`,
  recipeById: (id) => `${API_BASE_URL}/api/workbench/recipes/${id}`,
  recipeCheck: (id) => `${API_BASE_URL}/api/workbench/recipes/${id}/check`,
  recipeRun: (id) => `${API_BASE_URL}/api/workbench/recipes/${id}/run`,
  recipeExport: (id) => `${API_BASE_URL}/api/workbench/recipes/${id}/export`,

  uploadDataset: `${API_BASE_URL}/api/ingestion/dataset`,
  datasets: `${API_BASE_URL}/api/datasets`,
  datasetById: (id) => `${API_BASE_URL}/api/datasets/${id}`,
  datasetFields: (id) => `${API_BASE_URL}/api/datasets/${id}/fields`,
  datasetPreview: (id, limit = 50) => `${API_BASE_URL}/api/datasets/${id}/preview?limit=${limit}`,

  me: `${API_BASE_URL}/api/me`,
  invites: `${API_BASE_URL}/api/invites`,
  acceptInvite: `${API_BASE_URL}/api/invites/accept`,

  health: `${API_BASE_URL}/api/health`,

  // Group consolidation
  consolidationGroups: `${API_BASE_URL}/api/consolidation/groups`,
  consolidationGroup: (id) => `${API_BASE_URL}/api/consolidation/groups/${id}`,
  consolidationDemo: `${API_BASE_URL}/api/consolidation/demo`,
  consolidationMappings: (entityId) => `${API_BASE_URL}/api/consolidation/entities/${entityId}/mappings`,
  consolidationSuggest: (entityId) => `${API_BASE_URL}/api/consolidation/entities/${entityId}/mappings/suggest`,
  consolidationApproveMappings: (entityId) => `${API_BASE_URL}/api/consolidation/entities/${entityId}/mappings/approve`,
  consolidationMapping: (id) => `${API_BASE_URL}/api/consolidation/mappings/${id}`,
  consolidationRates: (groupId, month) => `${API_BASE_URL}/api/consolidation/groups/${groupId}/rates/${month}`,
  consolidationRuns: (groupId, month) => `${API_BASE_URL}/api/consolidation/groups/${groupId}/runs${month ? `?month=${month}` : ''}`,
  consolidationRun: (id) => `${API_BASE_URL}/api/consolidation/runs/${id}`,
  consolidationElimination: (id) => `${API_BASE_URL}/api/consolidation/eliminations/${id}`,
  consolidationApprove: (id) => `${API_BASE_URL}/api/consolidation/runs/${id}/approve`,
  consolidationReopen: (id) => `${API_BASE_URL}/api/consolidation/runs/${id}/reopen`,
  consolidationDrill: (id, code) => `${API_BASE_URL}/api/consolidation/runs/${id}/drill/${encodeURIComponent(code)}`,
  consolidationEvidence: (id) => `${API_BASE_URL}/api/consolidation/runs/${id}/evidence`,
  consolidationAuditVerify: `${API_BASE_URL}/api/consolidation/audit/verify`,
  consolidationEntity: (id) => `${API_BASE_URL}/api/consolidation/entities/${id}`,
  consolidationAccess: `${API_BASE_URL}/api/consolidation/access`,
  consolidationAccessUser: (userId) => `${API_BASE_URL}/api/consolidation/access/${userId}`,

  // Month-end close (v1/PROBLEM.md)
  closeSources: `${API_BASE_URL}/api/close/sources`,
  closePeriods: `${API_BASE_URL}/api/close/periods`,
  closePeriod: (id) => `${API_BASE_URL}/api/close/periods/${id}`,
  closeRun: (id) => `${API_BASE_URL}/api/close/periods/${id}/run`,
  closeApprove: (id) => `${API_BASE_URL}/api/close/periods/${id}/approve`,
  closeReopen: (id) => `${API_BASE_URL}/api/close/periods/${id}/reopen`,
  closeEvidence: (id) => `${API_BASE_URL}/api/close/periods/${id}/evidence`,
  closeException: (id) => `${API_BASE_URL}/api/close/exceptions/${id}`,
  closeVariance: (id) => `${API_BASE_URL}/api/close/variances/${id}`,
  closeInput: (id, kind) => `${API_BASE_URL}/api/close/periods/${id}/inputs/${kind}`,
  closeBudgetTemplate: (id) => `${API_BASE_URL}/api/close/periods/${id}/inputs/budget/template`,
  closeLedgerFileCreate: `${API_BASE_URL}/api/close/ledgers/file`,
  closeLedgerFiles: (id) => `${API_BASE_URL}/api/close/ledgers/${id}/files`,
  closeLedgerUpload: (id, kind) => `${API_BASE_URL}/api/close/ledgers/${id}/files/${kind}`,
  closeLedgerFileDelete: (id, fileId) => `${API_BASE_URL}/api/close/ledgers/${id}/files/${fileId}`,
  closeLedgerTemplate: (kind) => `${API_BASE_URL}/api/close/ledgers/templates/${kind}`,
  closeNetsuite: `${API_BASE_URL}/api/close/ledgers/netsuite`,
  closePolicy: `${API_BASE_URL}/api/close/policy`,

  // Document library (Harvey-like RAG)
  documents: `${API_BASE_URL}/api/documents`,
  documentById: (id) => `${API_BASE_URL}/api/documents/${id}`,

  // Public API keys (owners) and the API's own reference docs
  apiKeys: `${API_BASE_URL}/api/api-keys`,
  apiKeyById: (id) => `${API_BASE_URL}/api/api-keys/${id}`,
  publicApiDocs: `${API_BASE_URL}/v1/docs`,
};

/** Raised when the request never reached the server (offline, DNS, CORS, backend down). */
function networkError() {
  const err = new Error('Cannot reach the Sidwell server. Check your connection and try again.');
  err.status = 0;
  err.isNetworkError = true;
  return err;
}

/**
 * fetch wrapper that attaches the Firebase ID token and JSON headers.
 * Throws an Error with the backend `detail` message on non-2xx, or a friendly
 * network-error message when the request never reached the server.
 */
export async function apiFetch(url, { method = 'GET', body, headers = {} } = {}) {
  const token = await getIdToken();
  let res;
  try {
    res = await fetch(url, {
      method,
      headers: {
        ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...headers,
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw networkError();
  }
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = (data && data.detail) || res.statusText || 'Request failed';
    const message = typeof detail === 'string' ? detail : (detail && detail.message) || JSON.stringify(detail);
    const err = new Error(message);
    err.status = res.status;
    err.detail = detail; // structured detail, e.g. a recipe's input changes
    throw err;
  }
  return data;
}

/** POST JSON (or GET, when body is undefined) and save the binary response (CSV/XLSX) as a download. */
export async function apiDownload(url, body, fallbackName = 'sidwell-output') {
  const token = await getIdToken();
  let res;
  try {
    res = await fetch(url, body === undefined
      ? { method: 'GET', headers: token ? { Authorization: `Bearer ${token}` } : {} }
      : {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify(body),
      });
  } catch {
    throw networkError();
  }
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch { /* not JSON */ }
    const err = new Error(typeof detail === 'string' ? detail : detail.message || 'Download failed');
    err.status = res.status;
    err.detail = detail;
    throw err;
  }
  const blob = await res.blob();
  const match = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') || '');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = match ? match[1] : fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  return { reconciliation: res.headers.get('X-Sidwell-Reconciliation') };
}

/** multipart/form-data upload with the Firebase token attached. */
export async function apiUpload(url, formData) {
  const token = await getIdToken();
  let res;
  try {
    res = await fetch(url, {
      method: 'POST',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: formData,
    });
  } catch {
    throw networkError();
  }
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = (data && data.detail) || res.statusText || 'Upload failed';
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return data;
}

export default API_BASE_URL;
