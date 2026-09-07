// Centralized API configuration for Sidwell Frontend
// In production with Firebase Hosting rewrites or in local development with proxy,
// relative URLs (/api/...) are routed seamlessly to the FastAPI backend.

import { getIdToken } from '../firebase';

const API_BASE_URL = process.env.REACT_APP_API_BASE_URL || (process.env.NODE_ENV === 'production' ? 'https://sidwell-backend.onrender.com' : 'http://localhost:8000');

export const API_ENDPOINTS = {
  chat: `${API_BASE_URL}/api/chat/message`,
  chatStream: `${API_BASE_URL}/api/chat/stream`,
  history: `${API_BASE_URL}/api/chat/history`,

  sources: `${API_BASE_URL}/api/sources`,
  testSource: `${API_BASE_URL}/api/sources/test`,
  sourceById: (id) => `${API_BASE_URL}/api/sources/${id}`,
  sourceTest: (id) => `${API_BASE_URL}/api/sources/${id}/test`,
  sourceTables: (id) => `${API_BASE_URL}/api/sources/${id}/tables`,

  uploadDataset: `${API_BASE_URL}/api/ingestion/dataset`,
  datasets: `${API_BASE_URL}/api/datasets`,
  datasetById: (id) => `${API_BASE_URL}/api/datasets/${id}`,
  datasetFields: (id) => `${API_BASE_URL}/api/datasets/${id}/fields`,
  datasetPreview: (id, limit = 50) => `${API_BASE_URL}/api/datasets/${id}/preview?limit=${limit}`,

  health: `${API_BASE_URL}/api/health`,
};

/**
 * fetch wrapper that attaches the Firebase ID token and JSON headers.
 * Throws an Error with the backend `detail` message on non-2xx.
 */
export async function apiFetch(url, { method = 'GET', body, headers = {} } = {}) {
  const token = await getIdToken();
  const res = await fetch(url, {
    method,
    headers: {
      ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...headers,
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = (data && data.detail) || res.statusText || 'Request failed';
    const err = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
    err.status = res.status;
    throw err;
  }
  return data;
}

/** multipart/form-data upload with the Firebase token attached. */
export async function apiUpload(url, formData) {
  const token = await getIdToken();
  const res = await fetch(url, {
    method: 'POST',
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: formData,
  });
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
