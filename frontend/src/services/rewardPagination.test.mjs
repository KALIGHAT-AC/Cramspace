import test from 'node:test';
import assert from 'node:assert/strict';
import {
  normalizeRewardPagination,
  resolveRewardPage,
  rewardPaginationForPage,
} from './rewardPagination.mjs';

test('initial inbox load uses the first page with integer query values', () => {
  assert.deepEqual(rewardPaginationForPage(undefined), { limit: 20, skip: 0 });
});

test('Refresh event argument preserves the current page instead of becoming an offset', () => {
  assert.equal(resolveRewardPage({ type: 'click' }, 2), 2);
  assert.deepEqual(rewardPaginationForPage(resolveRewardPage({ type: 'click' }, 2)), { limit: 20, skip: 40 });
});

test('subsequent pages produce a non-negative integer offset', () => {
  assert.deepEqual(rewardPaginationForPage(3), { limit: 20, skip: 60 });
});

test('empty inbox uses valid first-page pagination', () => {
  assert.deepEqual(rewardPaginationForPage(0), { limit: 20, skip: 0 });
});

test('missing, null, empty, invalid, negative and fractional pagination values are normalized', () => {
  for (const invalid of [undefined, null, '', 'not-a-number', -1, 1.5, NaN, Infinity]) {
    assert.deepEqual(normalizeRewardPagination(invalid, invalid), { limit: 50, skip: 0 });
  }
});

test('pagination accepts valid integer values and bounds the page size', () => {
  assert.deepEqual(normalizeRewardPagination(20, 40), { limit: 20, skip: 40 });
  assert.deepEqual(normalizeRewardPagination(500, 0), { limit: 100, skip: 0 });
});
