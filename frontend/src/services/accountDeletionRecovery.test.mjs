import test from 'node:test';
import assert from 'node:assert/strict';
import { clearPendingDeletion, hasPendingDeletion, readPendingDeletion, savePendingDeletion } from './accountDeletionRecovery.mjs';

const key = 'a3aeb905-9529-4234-90f2-cf3bb43d87cb';

function memoryStorage() {
  const values = new Map();
  return {
    getItem: (name) => values.get(name) ?? null,
    setItem: (name, value) => values.set(name, value),
    removeItem: (name) => values.delete(name),
    values,
  };
}

test('pending deletion UUID survives page reload and is scoped to its user', () => {
  const storage = memoryStorage();
  savePendingDeletion(storage, 'user-uuid', key);
  const persisted = JSON.parse(storage.values.get('cramspace_pending_account_deletion'));
  assert.deepEqual(Object.keys(persisted).sort(), ['idempotencyKey', 'userId']);
  assert.equal(hasPendingDeletion(storage), true);
  assert.equal(readPendingDeletion(storage, 'user-uuid'), key);
  assert.equal(readPendingDeletion(storage, 'another-user'), null);
  assert.equal(storage.values.size, 0);
  assert.doesNotMatch(JSON.stringify(persisted), /password|secret/i);
});

test('retry uses the saved idempotency key until confirmed completion clears it', () => {
  const storage = memoryStorage();
  savePendingDeletion(storage, 'user-uuid', key);
  const retryKey = readPendingDeletion(storage, 'user-uuid');
  assert.equal(retryKey, key);
  clearPendingDeletion(storage);
  assert.equal(readPendingDeletion(storage, 'user-uuid'), null);
});

test('malformed recovery state is discarded', () => {
  const storage = memoryStorage();
  storage.setItem('cramspace_pending_account_deletion', JSON.stringify({ userId: 'user-uuid', idempotencyKey: 'not-a-uuid' }));
  assert.equal(readPendingDeletion(storage, 'user-uuid'), null);
  assert.equal(storage.values.size, 0);
});
