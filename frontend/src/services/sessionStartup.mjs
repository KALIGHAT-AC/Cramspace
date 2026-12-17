export const AUTH_TOKEN_STORAGE_KEY = 'cramspace_token';
export const AUTH_USER_STORAGE_KEY = 'cramspace_user';
export const ACTIVE_TAB_SESSION_KEY = 'cramspace_active_tab_session';
export const ACTIVE_VIEW_STORAGE_KEY = 'cramspace_active_view';

const RESTORABLE_VIEWS = new Set(['dashboard', 'leaderboard', 'profile', 'settings', 'contact', 'developer']);

/** Remove the previous authenticated session without touching unrelated browser state. */
export function clearPersistedAuthentication(storage) {
  try {
    storage.removeItem(AUTH_TOKEN_STORAGE_KEY);
    storage.removeItem(AUTH_USER_STORAGE_KEY);
    return true;
  } catch {
    return false;
  }
}

export function initializeClientSession(sessionStorage, localStorage) {
  try {
    const activeTab = sessionStorage.getItem(ACTIVE_TAB_SESSION_KEY) === 'active';
    if (!activeTab) {
      clearPersistedAuthentication(localStorage);
      sessionStorage.removeItem(ACTIVE_VIEW_STORAGE_KEY);
      sessionStorage.setItem(ACTIVE_TAB_SESSION_KEY, 'active');
      return { user: null, view: 'auth', restoring: false };
    }

    const token = localStorage.getItem(AUTH_TOKEN_STORAGE_KEY);
    const serializedUser = localStorage.getItem(AUTH_USER_STORAGE_KEY);
    const user = serializedUser ? JSON.parse(serializedUser) : null;
    if (token && user && typeof user.id === 'string' && user.id && !user.isGuest) {
      const savedView = sessionStorage.getItem(ACTIVE_VIEW_STORAGE_KEY);
      return {
        user,
        view: RESTORABLE_VIEWS.has(savedView) ? savedView : 'dashboard',
        restoring: true,
      };
    }

    clearPersistedAuthentication(localStorage);
    sessionStorage.removeItem(ACTIVE_VIEW_STORAGE_KEY);
    return { user: null, view: 'auth', restoring: false };
  } catch {
    clearPersistedAuthentication(localStorage);
    try { sessionStorage.removeItem(ACTIVE_VIEW_STORAGE_KEY); } catch { /* Storage may be unavailable. */ }
    return { user: null, view: 'auth', restoring: false };
  }
}

export function persistAuthenticatedView(sessionStorage, view, hasAuthenticatedUser) {
  try {
    if (hasAuthenticatedUser && RESTORABLE_VIEWS.has(view)) {
      sessionStorage.setItem(ACTIVE_VIEW_STORAGE_KEY, view);
    } else {
      sessionStorage.removeItem(ACTIVE_VIEW_STORAGE_KEY);
    }
  } catch {
    // A storage failure only loses page restoration; it never grants access.
  }
}

export async function verifyRestoredSession(getProfile, localStorage) {
  try {
    const profile = await getProfile();
    if (!profile || typeof profile.id !== 'string' || !profile.id || profile.isGuest) {
      throw new Error('Authenticated profile response is invalid.');
    }
    return { valid: true, profile };
  } catch {
    clearPersistedAuthentication(localStorage);
    return { valid: false, profile: null };
  }
}
