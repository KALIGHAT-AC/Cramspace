import test from 'node:test';
import assert from 'node:assert/strict';
import { extractApiErrorMessage } from './apiError.mjs';

test('formats FastAPI validation error arrays without object coercion or input leakage', () => {
  const message = extractApiErrorMessage({
    response: {
      status: 422,
      data: { detail: [
        { loc: ['body', 'reason'], msg: 'Field required', input: 'sensitive value' },
        { loc: ['body', 'amount'], msg: 'Input should be a valid integer', input: 'not-an-int' },
      ] },
    },
  });
  assert.equal(message, 'reason: Field required; amount: Input should be a valid integer');
  assert.doesNotMatch(message, /sensitive|not-an-int|\[object Object\]/);
});

test('preserves a safe string FastAPI detail', () => {
  assert.equal(extractApiErrorMessage({ response: { status: 409, data: { detail: 'Deduction exceeds the current balance.' } } }), 'Deduction exceeds the current balance.');
});

test('extracts a message from a structured detail object', () => {
  assert.equal(extractApiErrorMessage({ response: { status: 400, data: { detail: { message: 'Invalid operation.' } } } }), 'Invalid operation.');
});

test('uses a safe status message for unexpected object responses', () => {
  assert.equal(extractApiErrorMessage({ response: { status: 500, data: { detail: { diagnostic: 'private backend detail' } } } }), 'The server could not confirm completion. Reconcile the result before retrying with the same idempotency key.');
  assert.equal(extractApiErrorMessage({ response: { status: 503, data: { detail: 'MongoServerError: transaction host details' } } }), 'The server could not confirm completion. Reconcile the result before retrying with the same idempotency key.');
});

test('does not expose stack traces or connection credentials', () => {
  assert.equal(extractApiErrorMessage({ response: { status: 500, data: { detail: 'Traceback (most recent call last): secret' } } }), 'The server could not confirm completion. Reconcile the result before retrying with the same idempotency key.');
  assert.equal(extractApiErrorMessage({ response: { status: 400, data: { detail: 'mongodb+srv://user:password@host/db' } } }), 'The request failed (HTTP 400).');
});

test('explains network failures without claiming the mutation failed', () => {
  const message = extractApiErrorMessage({ code: 'ERR_NETWORK', message: 'Network Error' });
  assert.match(message, /outcome may be unknown/);
  assert.doesNotMatch(message, /Network Error/);
});
