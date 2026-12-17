import assert from 'node:assert/strict';
import test from 'node:test';

import {
  applyConfirmedChapterUnlock,
  isUnlockOutcomeUncertain,
  reconcileChapterUnlock,
} from './chapterUnlock.mjs';

test('confirmed purchase remains successful when profile refresh fails', async () => {
  let updatedUser;
  const result = await applyConfirmedChapterUnlock({
    user: { cramcoins: 200, unlockedChapters: [] },
    response: { chapter_id: 'geometry', balance: 125 },
    chapterId: 'geometry',
    updateUser: (user) => { updatedUser = user; },
    refreshProfile: async () => { throw new Error('profile unavailable'); },
  });

  assert.equal(result.confirmed, true);
  assert.equal(result.profileRefreshed, false);
  assert.equal(updatedUser.cramcoins, 125);
  assert.deepEqual(updatedUser.unlockedChapters, ['geometry']);
});

test('ambiguous response reconciles to confirmed entitlement from profile', async () => {
  let refreshCalls = 0;
  const result = await reconcileChapterUnlock(
    { status: 503 },
    'geometry',
    async () => {
      refreshCalls += 1;
      return { cramcoins: 125, unlocked_chapters: ['geometry'] };
    },
  );

  assert.equal(refreshCalls, 1);
  assert.equal(result.status, 'confirmed');
});

test('ambiguous response with no entitlement is not reported as insufficient funds', async () => {
  const result = await reconcileChapterUnlock(
    { status: 503 },
    'geometry',
    async () => ({ cramcoins: 200, unlocked_chapters: [] }),
  );

  assert.equal(result.status, 'unconfirmed');
  assert.equal(isUnlockOutcomeUncertain({ status: 503 }), true);
});

test('network failure triggers reconciliation and remains unknown if profile cannot load', async () => {
  let refreshCalls = 0;
  const result = await reconcileChapterUnlock(
    new Error('network failure'),
    'geometry',
    async () => {
      refreshCalls += 1;
      throw new Error('profile unavailable');
    },
  );

  assert.equal(refreshCalls, 1);
  assert.equal(result.status, 'unknown');
});

test('definitive insufficient-balance response does not trigger reconciliation', async () => {
  let refreshCalls = 0;
  const result = await reconcileChapterUnlock(
    { status: 400 },
    'geometry',
    async () => {
      refreshCalls += 1;
      return { unlockedChapters: [] };
    },
  );

  assert.equal(refreshCalls, 0);
  assert.equal(result.status, 'definite_failure');
  assert.equal(isUnlockOutcomeUncertain({ status: 400 }), false);
});
