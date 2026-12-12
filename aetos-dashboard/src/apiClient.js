const API_BASE_URL = (
  // An explicit REACT_APP_API_BASE_URL wins (Docker sets one). Otherwise production
  // builds call the same origin, where the Vercel deployment forwards /api/* to
  // the API project; `npm start` talks to a local Flask server.
  process.env.REACT_APP_API_BASE_URL ??
    (process.env.NODE_ENV === 'production' ? '' : 'http://127.0.0.1:5000')
).replace(/\/+$/, '');

const TOKEN_STORAGE_KEY = 'aetos_jwt_token';

// Optional read-only token baked in at build time for local evaluation.
// Only ever set this to the server's AETOS_DEMO_TOKEN, never to a full API key.
const DEMO_TOKEN = (process.env.REACT_APP_DEMO_TOKEN || '').trim();

export function hasDemoToken() {
  return DEMO_TOKEN.length > 0;
}

export function getStoredToken() {
  try {
    return sessionStorage.getItem(TOKEN_STORAGE_KEY) || '';
  } catch {
    return '';
  }
}

export function setStoredToken(token) {
  try {
    if (token) {
      sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage errors in restricted environments
  }
}

export function clearStoredToken() {
  setStoredToken('');
}

export function extractErrorMessage(payload, fallbackMessage) {
  if (payload && payload.error && typeof payload.error === 'object') {
    const reqSuffix = payload.error.request_id
      ? ` (Request ID: ${payload.error.request_id})`
      : '';
    return `${payload.error.message || fallbackMessage}${reqSuffix}`;
  }
  if (payload && typeof payload.error === 'string') {
    return payload.error;
  }
  return fallbackMessage;
}

export async function apiFetch(path, options = {}) {
  const token = getStoredToken() || DEMO_TOKEN;
  const headers = {
    ...(options.headers || {}),
  };

  if (token && !headers.Authorization && !headers['X-API-Key']) {
    headers.Authorization = `Bearer ${token}`;
  }

  return fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers,
  });
}

export async function exchangeApiKeyForToken(apiKey) {
  const response = await fetch(`${API_BASE_URL}/api/auth/token`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-API-Key': apiKey,
    },
    body: JSON.stringify({ subject: 'aetos-dashboard' }),
  });

  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(extractErrorMessage(payload, 'Authentication failed.'));
  }

  setStoredToken(payload.access_token);
  return payload;
}

export { API_BASE_URL };
