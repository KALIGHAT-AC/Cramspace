import test from 'node:test';
import assert from 'node:assert/strict';
import { MAX_CRAMCOIN_ADJUSTMENT, validateCramcoinAdjustment } from './cramcoinAdjustment.mjs';

test('accepts bounded integer add, deduct, and set operations with meaningful reasons', () => {
  for (const operation of ['add', 'deduct']) assert.equal(validateCramcoinAdjustment(operation, 25, 'Approved test adjustment'), null);
  assert.equal(validateCramcoinAdjustment('set', 0, 'Reset test balance'), null);
  assert.equal(validateCramcoinAdjustment('add', MAX_CRAMCOIN_ADJUSTMENT, 'Approved test adjustment'), null);
});

test('rejects amounts that would fail backend request validation', () => {
  assert.equal(validateCramcoinAdjustment('set', '', 'Reset test balance'), 'Enter an amount.');
  assert.match(validateCramcoinAdjustment('add', 0, 'Approved test adjustment'), /greater than 0/);
  assert.match(validateCramcoinAdjustment('deduct', -1, 'Approved test adjustment'), /whole-number amount/);
  assert.match(validateCramcoinAdjustment('set', MAX_CRAMCOIN_ADJUSTMENT + 1, 'Approved test adjustment'), /whole-number amount/);
  assert.match(validateCramcoinAdjustment('add', 1.5, 'Approved test adjustment'), /whole-number amount/);
});

test('rejects missing or short reasons before sending a request', () => {
  assert.match(validateCramcoinAdjustment('add', 1, ''), /at least 10/);
  assert.match(validateCramcoinAdjustment('add', 1, '    short   '), /at least 10/);
});

test('rejects unsupported operations and overlong reasons', () => {
  assert.match(validateCramcoinAdjustment('multiply', 1, 'Approved test adjustment'), /valid balance operation/);
  assert.match(validateCramcoinAdjustment('set', 1, 'x'.repeat(501)), /500 characters/);
});
