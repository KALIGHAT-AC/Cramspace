export const MAX_CRAMCOIN_ADJUSTMENT = 1_000_000_000;

export function validateCramcoinAdjustment(operation, amount, reason) {
  if (!['add', 'deduct', 'set'].includes(operation)) return 'Choose a valid balance operation.';
  if (typeof amount === 'string' && amount.trim() === '') return 'Enter an amount.';
  const numericAmount = typeof amount === 'number' ? amount : Number(amount);
  if (!Number.isSafeInteger(numericAmount) || numericAmount < 0 || numericAmount > MAX_CRAMCOIN_ADJUSTMENT || (operation !== 'set' && numericAmount === 0)) {
    const range = operation === 'set' ? 'from 0' : 'greater than 0';
    return `Enter a whole-number amount ${range} through ${MAX_CRAMCOIN_ADJUSTMENT.toLocaleString()}.`;
  }
  if (typeof reason !== 'string' || reason.trim().length < 10) {
    return 'Enter a reason with at least 10 non-whitespace characters.';
  }
  if (reason.trim().length > 500) return 'The reason must be 500 characters or fewer.';
  return null;
}
