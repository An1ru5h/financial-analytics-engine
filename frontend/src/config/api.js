// Centralized API configuration for Sidwell Frontend
// In production with Firebase Hosting rewrites or in local development with proxy,
// relative URLs (/api/...) are routed seamlessly to the FastAPI backend.

import { getIdToken } from '../firebase';
import { createSSEParser } from './sse';

const API_BASE_URL = process.env.REACT_APP_API_BASE_URL || (process.env.NODE_ENV === 'production' ? 'https://sidwell-backend-hjfr.onrender.com' : 'http://localhost:8000');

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
  // Liveness only: it answers without touching the database, so a slow reply
  // means the server itself is still starting -- not that Postgres is cold.
  // That distinction is the whole point of using it to detect a wake-up.
  healthLive: `${API_BASE_URL}/api/health/live`,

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
  // Starts the same work on a worker thread and answers 202 {run_id};
  // closeRunState is then polled while it runs. closeRun above is kept
  // because it is what the public API calls and what InputsPanel reruns.
  closeRunAsync: (id) => `${API_BASE_URL}/api/close/periods/${id}/run-async`,
  closeRunState: (id) => `${API_BASE_URL}/api/close/runs/${id}`,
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
  closeErp: (slug) => `${API_BASE_URL}/api/close/ledgers/${slug}`,
  closePolicy: `${API_BASE_URL}/api/close/policy`,

  // Quarter review sandbox (in-memory sessions)
  sandboxSessions: `${API_BASE_URL}/api/sandbox/sessions`,
  sandboxSession: (id) => `${API_BASE_URL}/api/sandbox/sessions/${id}`,
  sandboxFile: (id, kind) => `${API_BASE_URL}/api/sandbox/sessions/${id}/files/${kind}`,
  sandboxScrubPreview: (id) => `${API_BASE_URL}/api/sandbox/sessions/${id}/scrub/preview`,
  sandboxScrub: (id) => `${API_BASE_URL}/api/sandbox/sessions/${id}/scrub`,
  sandboxContext: (id) => `${API_BASE_URL}/api/sandbox/sessions/${id}/context`,
  sandboxRun: (id) => `${API_BASE_URL}/api/sandbox/sessions/${id}/run`,
  sandboxRule: (id, rule) => `${API_BASE_URL}/api/sandbox/sessions/${id}/rules/${rule}`,
  sandboxAiPayload: (id) => `${API_BASE_URL}/api/sandbox/sessions/${id}/ai-payload`,
  sandboxAi: (id) => `${API_BASE_URL}/api/sandbox/sessions/${id}/ai`,
  sandboxSignoff: (id) => `${API_BASE_URL}/api/sandbox/sessions/${id}/signoff`,
  sandboxActions: (id) => `${API_BASE_URL}/api/sandbox/sessions/${id}/actions`,
  sandboxTransactions: (id) => `${API_BASE_URL}/api/sandbox/sessions/${id}/transactions`,
  sandboxExport: (id) => `${API_BASE_URL}/api/sandbox/sessions/${id}/export`,
  sandboxMaskingRules: `${API_BASE_URL}/api/sandbox/masking-rules`,
  sandboxLedgers: `${API_BASE_URL}/api/sandbox/ledgers`,
  sandboxFromLedger: `${API_BASE_URL}/api/sandbox/sessions/from-ledger`,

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
 * How long any one request may take before it is abandoned.
 *
 * `fetch` has no timeout of its own: a request to a sleeping or wedged server
 * stays pending indefinitely, and the caller's loading state stays on screen
 * with nothing to explain it. That is the single most common way this app
 * looked broken when it was merely waiting.
 *
 * 30s is deliberately generous. A cold start on a sleeping free-tier host can
 * take most of that, so a tighter limit would abandon requests that were going
 * to succeed. Callers that know their work is slower (a close run, a large
 * upload) pass their own `timeoutMs`.
 */
const REQUEST_TIMEOUT_MS = 30000;

/** Raised when the server was reachable but never finished answering in time. */
function timeoutError(ms) {
  const err = new Error(
    `The Sidwell server did not respond within ${Math.round(ms / 1000)}s. `
    + 'It may be starting up — try again in a moment.'
  );
  err.status = 0;
  err.isNetworkError = true;
  err.isTimeout = true;
  return err;
}

/**
 * An AbortSignal that fires after `ms`, and also when the caller's own
 * `external` signal fires.
 *
 * Composed by hand rather than with `AbortSignal.any`, which is too recent to
 * rely on in every browser this has to run in. `timedOut` lets the caller tell
 * the two cases apart: a timeout is an error to report, while a caller's abort
 * (hitting Stop) is an expected unwind and must stay an AbortError.
 */
function abortAfter(ms, external) {
  const controller = new AbortController();
  const state = { timedOut: false, done: () => {}, signal: controller.signal };

  const timer = setTimeout(() => {
    state.timedOut = true;
    controller.abort();
  }, ms);

  const onExternal = () => controller.abort();
  if (external) {
    if (external.aborted) controller.abort();
    else external.addEventListener('abort', onExternal, { once: true });
  }

  state.done = () => {
    clearTimeout(timer);
    if (external) external.removeEventListener('abort', onExternal);
  };
  return state;
}

/**
 * fetch wrapper that attaches the Firebase ID token and JSON headers.
 * Throws an Error with the backend `detail` message on non-2xx, or a friendly
 * network-error message when the request never reached the server.
 */
export async function apiFetch(
  url,
  { method = 'GET', body, headers = {}, timeoutMs = REQUEST_TIMEOUT_MS, signal } = {}
) {
  const token = await getIdToken();
  const guard = abortAfter(timeoutMs, signal);
  let res;
  let text;
  try {
    res = await fetch(url, {
      method,
      headers: {
        ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...headers,
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: guard.signal,
    });
    // Reading the body stays inside the guarded window. A server that sends
    // headers and then stalls mid-body is just as stuck as one that never
    // answered, and clearing the timer at the end of `fetch` would miss it.
    text = await res.text();
  } catch (err) {
    if (guard.timedOut) throw timeoutError(timeoutMs);
    // The caller aborted on purpose (a Stop button, an unmounting screen).
    // That is not a failure to report, so it keeps its AbortError identity.
    if (err && err.name === 'AbortError') throw err;
    throw networkError();
  } finally {
    guard.done();
  }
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

/**
 * How long to wait for *any* byte before deciding the stream is dead.
 * The backend sends a keep-alive comment every 15s even while a long step is
 * running, so silence for three times that long means the connection is gone,
 * not that the server is thinking.
 */
const STREAM_IDLE_MS = 45000;

function streamStalled() {
  const err = new Error('The connection to the Sidwell server stopped responding.');
  err.status = 0;
  err.isNetworkError = true;
  return err;
}

async function errorFromResponse(res) {
  const text = await res.text().catch(() => '');
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  const detail = (data && data.detail) || res.statusText || 'Request failed';
  const message = typeof detail === 'string' ? detail : (detail && detail.message) || JSON.stringify(detail);
  const err = new Error(message);
  err.status = res.status;
  err.detail = detail;
  return err;
}

/**
 * POST and read a Server-Sent Event stream, calling `onEvent` once per event.
 *
 * `EventSource` cannot be used here: it only does GET and cannot carry an
 * Authorization header, and this endpoint needs both POST and the Firebase
 * token. So the body is read with a stream reader and framed by
 * `createSSEParser`.
 *
 * Resolves when the server closes the stream. Rejects on a transport failure,
 * on a non-2xx (with the same Error shape `apiFetch` throws, so a 429 or 503
 * is distinguishable by `.status`), or on `signal` being aborted. A caller
 * that has not yet seen an event can safely fall back to the plain endpoint.
 */
export async function apiStream(url, { body, onEvent, signal, idleMs = STREAM_IDLE_MS } = {}) {
  const token = await getIdToken();
  let res;
  try {
    res = await fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(body),
      signal,
    });
  } catch (err) {
    if (err && err.name === 'AbortError') throw err;
    throw networkError();
  }

  if (!res.ok) throw await errorFromResponse(res);
  // No readable body means this environment cannot stream at all (an old
  // browser, or a proxy that buffered the whole response). Treated as a
  // transport failure so the caller falls back rather than hanging.
  if (!res.body || typeof res.body.getReader !== 'function') throw streamStalled();

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  const parser = createSSEParser(onEvent);

  const readOrStall = () => {
    let timer;
    const stall = new Promise((_, reject) => {
      timer = setTimeout(() => reject(streamStalled()), idleMs);
    });
    return Promise.race([reader.read(), stall]).finally(() => clearTimeout(timer));
  };

  try {
    for (;;) {
      const { done, value } = await readOrStall();
      if (done) break;
      parser.push(decoder.decode(value, { stream: true }));
    }
    parser.push(decoder.decode());
    parser.flush();
  } finally {
    // Tell the server we have stopped reading. Harmless if already finished.
    try {
      await reader.cancel();
    } catch {
      /* the stream was already closed */
    }
  }
}

/** POST JSON (or GET, when body is undefined) and save the binary response (CSV/XLSX) as a download. */
export async function apiDownload(url, body, fallbackName = 'sidwell-output', { timeoutMs = 60000 } = {}) {
  const token = await getIdToken();
  // Longer than a plain request: the server builds the workbook before it can
  // send the first byte. Still bounded, so a wedged export stops the spinner.
  const guard = abortAfter(timeoutMs);
  let res;
  try {
    res = await fetch(url, body === undefined
      ? { method: 'GET', headers: token ? { Authorization: `Bearer ${token}` } : {}, signal: guard.signal }
      : {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify(body),
        signal: guard.signal,
      });
  } catch (err) {
    if (guard.timedOut) throw timeoutError(timeoutMs);
    if (err && err.name === 'AbortError') throw err;
    throw networkError();
  } finally {
    guard.done();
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
    const err = new Error(typeof detail === 'string' ? detail : (detail && detail.message) || JSON.stringify(detail));
    err.status = res.status;
    err.detail = detail;
    throw err;
  }
  return data;
}

export default API_BASE_URL;
