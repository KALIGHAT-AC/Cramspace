import test from 'node:test';
import assert from 'node:assert/strict';
import { BOOTLOADER_DURATION_MS, scheduleBootloaderCompletion } from './bootloader.mjs';

test('bootloader uses a brief configured duration', () => {
  assert.equal(BOOTLOADER_DURATION_MS, 900);
  assert.ok(BOOTLOADER_DURATION_MS >= 800 && BOOTLOADER_DURATION_MS <= 1000);
});

test('bootloader completion is scheduled once and cleanup cancels the timer', () => {
  let scheduledDelay;
  let callback;
  let clearedId;
  let completed = 0;
  const timers = {
    setTimeout: (fn, delay) => { callback = fn; scheduledDelay = delay; return 7; },
    clearTimeout: (id) => { clearedId = id; },
  };

  const cleanup = scheduleBootloaderCompletion(() => { completed += 1; }, timers);
  assert.equal(scheduledDelay, 900);
  callback();
  callback();
  assert.equal(completed, 1);
  cleanup();
  assert.equal(clearedId, undefined);

  const cancel = scheduleBootloaderCompletion(() => { completed += 1; }, timers);
  cancel();
  assert.equal(clearedId, 7);
  callback();
  assert.equal(completed, 1);
});
