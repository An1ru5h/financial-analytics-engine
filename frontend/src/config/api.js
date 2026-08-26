// Centralized API configuration for Sidwell Frontend
// In production with Firebase Hosting rewrites or in local development with proxy,
// relative URLs (/api/...) are routed seamlessly to the FastAPI backend.

const API_BASE_URL = process.env.REACT_APP_API_BASE_URL || '';

export const API_ENDPOINTS = {
  chat: `${API_BASE_URL}/api/chat/message`,
  connectors: `${API_BASE_URL}/api/connectors`,
  testConnector: `${API_BASE_URL}/api/connectors/test`,
  tables: `${API_BASE_URL}/api/connectors/tables`,
  previewTable: (tableName, limit = 100) => `${API_BASE_URL}/api/connectors/preview/${tableName}?limit=${limit}`,
  tableRowById: (tableName, rowId) => `${API_BASE_URL}/api/connectors/preview/${tableName}/rows/${rowId}`,
  tableRows: (tableName) => `${API_BASE_URL}/api/connectors/preview/${tableName}/rows`,
  connectorById: (id) => `${API_BASE_URL}/api/connectors/${id}`,
  tableByName: (tableName) => `${API_BASE_URL}/api/connectors/tables/${tableName}`,
  health: `${API_BASE_URL}/api/health`,
};

export default API_BASE_URL;
