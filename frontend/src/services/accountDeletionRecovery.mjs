const STORAGE_KEY = 'cramspace_pending_account_deletion';
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function readPendingDeletion(storage, userId) {
  try {
    const saved = JSON.parse(storage.getItem(STORAGE_KEY) || 'null');
    if (saved?.userId === userId && UUID_PATTERN.test(saved?.idempotencyKey || '')) {
      return saved.idempotencyKey;
    }
    if (saved) storage.removeItem(STORAGE_KEY);
  } catch {
    try { storage.removeItem(STORAGE_KEY); } catch { /* Storage may be unavailable. */ }
  }
  return null;
}

export function savePendingDeletion(storage, userId, idempotencyKey) {
  if (!userId || !UUID_PATTERN.test(idempotencyKey || '')) throw new Error('Invalid deletion recovery state.');
  storage.setItem(STORAGE_KEY, JSON.stringify({ userId, idempotencyKey }));
}

export function clearPendingDeletion(storage) {
  storage.removeItem(STORAGE_KEY);
}

export function hasPendingDeletion(storage) {
  try {
    const saved = JSON.parse(storage.getItem(STORAGE_KEY) || 'null');
    return Boolean(saved?.userId && UUID_PATTERN.test(saved?.idempotencyKey || ''));
  } catch {
    return false;
  }
}
