import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ACTIVE_TAB_SESSION_KEY,
  ACTIVE_VIEW_STORAGE_KEY,
  AUTH_TOKEN_STORAGE_KEY,
  AUTH_USER_STORAGE_KEY,
  clearPersistedAuthentication,
  initializeClientSession,
  persistAuthenticatedView,
  verifyRestoredSession,
} from './sessionStartup.mjs';

function makeStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    values,
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
  };
}

test('fresh application session clears old auth and opens Login / Sign Up', () => {
  const local = makeStorage({
    [AUTH_TOKEN_STORAGE_KEY]: 'previous-session-token',
    [AUTH_USER_STORAGE_KEY]: '{"id":"previous-user"}',
    'unrelated-setting': 'keep',
  });
  const tab = makeStorage();

  const session = initializeClientSession(tab, local);

  assert.deepEqual(session, { user: null, view: 'auth', restoring: false });
  assert.equal(local.getItem(AUTH_TOKEN_STORAGE_KEY), null);
  assert.equal(local.getItem(AUTH_USER_STORAGE_KEY), null);
  assert.equal(local.getItem('unrelated-setting'), 'keep');
  assert.equal(tab.getItem(ACTIVE_TAB_SESSION_KEY), 'active');
});

test('refresh during active tab session restores authenticated Dashboard', () => {
  const tab = makeStorage({
    [ACTIVE_TAB_SESSION_KEY]: 'active',
    [ACTIVE_VIEW_STORAGE_KEY]: 'dashboard',
  });
  const local = makeStorage({
    [AUTH_TOKEN_STORAGE_KEY]: 'active-tab-token',
    [AUTH_USER_STORAGE_KEY]: '{"id":"user-1","inGameName":"Learner"}',
  });

  const session = initializeClientSession(tab, local);

  assert.equal(session.restoring, true);
  assert.equal(session.user.id, 'user-1');
  assert.equal(session.view, 'dashboard');
  assert.equal(local.getItem(AUTH_TOKEN_STORAGE_KEY), 'active-tab-token');
});

test('refresh on Leaderboards restores Leaderboards after profile verification', () => {
  const tab = makeStorage({
    [ACTIVE_TAB_SESSION_KEY]: 'active',
    [ACTIVE_VIEW_STORAGE_KEY]: 'leaderboard',
  });
  const local = makeStorage({
    [AUTH_TOKEN_STORAGE_KEY]: 'active-tab-token',
    [AUTH_USER_STORAGE_KEY]: '{"id":"user-1"}',
  });

  const session = initializeClientSession(tab, local);

  assert.deepEqual({ view: session.view, restoring: session.restoring }, { view: 'leaderboard', restoring: true });
});

test('cached credentials remain provisional until backend profile validation succeeds', async () => {
  const tab = makeStorage({
    [ACTIVE_TAB_SESSION_KEY]: 'active',
    [ACTIVE_VIEW_STORAGE_KEY]: 'leaderboard',
  });
  const local = makeStorage({
    [AUTH_TOKEN_STORAGE_KEY]: 'expired-or-invalid-token',
    [AUTH_USER_STORAGE_KEY]: '{"id":"user-1"}',
  });

  const session = initializeClientSession(tab, local);
  assert.equal(session.restoring, true);

  const valid = await verifyRestoredSession(async () => ({ id: 'user-1' }), local);
  assert.equal(valid.valid, true);
  assert.equal(valid.profile.id, 'user-1');

  const expiredLocal = makeStorage({
    [AUTH_TOKEN_STORAGE_KEY]: 'expired-token',
    [AUTH_USER_STORAGE_KEY]: '{"id":"user-1"}',
  });
  const expired = await verifyRestoredSession(async () => { throw new Error('401 Unauthorized'); }, expiredLocal);
  assert.deepEqual(expired, { valid: false, profile: null });
  assert.equal(expiredLocal.getItem(AUTH_TOKEN_STORAGE_KEY), null);
  assert.equal(expiredLocal.getItem(AUTH_USER_STORAGE_KEY), null);

  const missingToken = initializeClientSession(tab, makeStorage({
    [AUTH_USER_STORAGE_KEY]: '{"id":"user-1"}',
  }));
  assert.deepEqual(missingToken, { user: null, view: 'auth', restoring: false });
});

test('explicit logout clears both auth entries and removes the protected view', () => {
  const local = makeStorage({
    [AUTH_TOKEN_STORAGE_KEY]: 'active-token',
    [AUTH_USER_STORAGE_KEY]: '{"id":"user-1"}',
  });
  const tab = makeStorage({
    [ACTIVE_TAB_SESSION_KEY]: 'active',
    [ACTIVE_VIEW_STORAGE_KEY]: 'settings',
  });

  assert.equal(clearPersistedAuthentication(local), true);
  persistAuthenticatedView(tab, 'auth', false);
  assert.equal(local.getItem(AUTH_TOKEN_STORAGE_KEY), null);
  assert.equal(local.getItem(AUTH_USER_STORAGE_KEY), null);
  assert.equal(tab.getItem(ACTIVE_VIEW_STORAGE_KEY), null);
});

test('storage failures do not produce a restored authenticated session', () => {
  const failingStorage = { getItem: () => { throw new Error('storage unavailable'); }, removeItem: () => {} };
  const session = initializeClientSession(failingStorage, failingStorage);
  assert.deepEqual(session, { user: null, view: 'auth', restoring: false });
});
