const cleanMessage = (value) => {
  if (typeof value !== 'string') return null;
  const message = value.replace(/[\r\n\t]+/g, ' ').trim();
  if (!message) return null;
  if (/traceback|mongodb(?:\+srv)?:\/\/|bearer\s+[a-z0-9._-]+|password\s*[:=]/i.test(message)) return null;
  return message.slice(0, 500);
};

const validationMessage = (entry) => {
  if (typeof entry === 'string') return cleanMessage(entry);
  if (!entry || typeof entry !== 'object') return null;

  const message = cleanMessage(entry.msg ?? entry.message);
  if (!message) return null;
  const location = Array.isArray(entry.loc)
    ? entry.loc.filter((part) => typeof part === 'string' && !['body', 'query', 'path', 'header'].includes(part))
    : [];
  const field = location.length ? String(location[location.length - 1]).slice(0, 80) : '';
  return field ? `${field}: ${message}` : message;
};

const fromDetail = (detail) => {
  const direct = cleanMessage(detail);
  if (direct) return direct;

  if (Array.isArray(detail)) {
    const messages = detail.map(validationMessage).filter(Boolean);
    if (messages.length) return [...new Set(messages)].join('; ').slice(0, 500);
  }

  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const message = cleanMessage(detail.message ?? detail.msg);
    if (message) return message;
  }
  return null;
};

/** Convert Axios/FastAPI errors to safe, readable text without stringifying objects. */
export function extractApiErrorMessage(error) {
  const response = error?.response;
  const data = response?.data;
  // Server errors can contain driver/database diagnostics. Keep those internal
  // even if a handler accidentally serializes them as HTTPException detail.
  if (response?.status >= 500) {
    return 'The server could not confirm completion. Reconcile the result before retrying with the same idempotency key.';
  }
  const detailMessage = fromDetail(data?.detail);
  if (detailMessage) return detailMessage;

  if (!response) {
    return 'The server could not be reached. The request outcome may be unknown; do not submit a new operation key.';
  }

  if (response.status === 401) return 'Your session is no longer authorized. Sign in again.';
  if (response.status === 403) return 'You do not have permission to perform this operation.';
  if (response.status === 404) return 'The requested account or record was not found.';
  if (response.status === 409) return 'The request conflicts with the current account state.';
  if (response.status === 422) return 'The request is invalid. Check the entered values and try again.';
  return cleanMessage(error?.message) || `The request failed (HTTP ${response.status}).`;
}

