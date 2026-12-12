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

const FRIENDLY_ERRORS = {
  authentication_required: {
    title: 'Sign-in required',
    message: 'This action needs a credential. Stored analyses load with the demo token; running one needs the operator API key.',
  },
  token_expired: {
    title: 'Session expired',
    message: 'Your operator session has expired. Sign in again with the API key.',
  },
  invalid_token: {
    title: 'Session not accepted',
    message: 'The API did not accept the current token. Sign in again with the API key.',
  },
  insufficient_scope: {
    title: 'Read-only demo',
    message:
      'The demo token can view stored analyses but cannot start new ones. Running an analysis needs the operator API key.',
  },
  invalid_api_key: {
    title: 'API key not accepted',
    message: 'Check the key and try again.',
  },
  jwt_not_configured: {
    title: 'Sign-in unavailable',
    message: 'This deployment cannot mint tokens (AETOS_JWT_SECRET is not set).',
  },
  job_queue_unavailable: {
    title: 'Analysis queue unavailable',
    message: 'The API cannot start analysis jobs right now. Try again later.',
  },
  http_429: {
    title: 'Too many requests',
    message: 'The API is rate-limiting requests. Wait a moment and try again.',
  },
};

// Turn an API error envelope ({ error: { type, code, message, request_id } }) or a
// non-JSON failure into { title, message, code, requestId } for display.
export function describeApiError(payload, status, fallbackMessage = 'The request failed.') {
  const err = payload && typeof payload.error === 'object' && payload.error ? payload.error : null;
  const code = err?.code || (status ? `http_${status}` : 'network_error');
  const requestId = err?.request_id || payload?.request_id || '';
  const known = FRIENDLY_ERRORS[code];
  if (known) return { ...known, code, requestId };
  if (code === 'invalid_topic' || code === 'invalid_num_documents') {
    return { title: 'Check the input', message: err?.message || fallbackMessage, code, requestId };
  }
  if (code === 'documents_not_found') {
    return { title: 'Nothing stored yet', message: err?.message || fallbackMessage, code, requestId };
  }
  if (code === 'network_error') {
    return {
      title: 'Cannot reach the API',
      message: 'The AETOS API did not respond. Check your connection and try again.',
      code,
      requestId,
    };
  }
  if (status === 504) {
    return {
      title: 'The server timed out',
      message: 'The request ran past the hosting time limit. Try again, or ask for fewer papers.',
      code,
      requestId,
    };
  }
  if (status >= 500) {
    return {
      title: 'The API hit an error',
      message: err?.message || 'Something went wrong on the server. Try again in a minute.',
      code,
      requestId,
    };
  }
  return {
    title: 'Request failed',
    message: (err && err.message) || (typeof payload?.error === 'string' ? payload.error : fallbackMessage),
    code,
    requestId,
  };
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
    const described = describeApiError(payload, response.status, 'Authentication failed.');
    const error = new Error(described.message);
    error.described = described;
    throw error;
  }

  setStoredToken(payload.access_token);
  return payload;
}

export { API_BASE_URL };
