const isNonNegativeInteger = (value) => Number.isSafeInteger(value) && value >= 0;

export function resolveRewardPage(requestedPage, currentPage = 0) {
  if (isNonNegativeInteger(requestedPage)) return requestedPage;
  return isNonNegativeInteger(currentPage) ? currentPage : 0;
}

export function normalizeRewardPagination(limit, skip) {
  const safeLimit = Number.isSafeInteger(limit) && limit > 0 ? Math.min(limit, 100) : 50;
  const safeSkip = isNonNegativeInteger(skip) ? skip : 0;
  return { limit: safeLimit, skip: safeSkip };
}

export function rewardPaginationForPage(page, pageSize = 20) {
  const safePage = resolveRewardPage(page);
  const safePageSize = Number.isSafeInteger(pageSize) && pageSize > 0 ? Math.min(pageSize, 100) : 20;
  return { limit: safePageSize, skip: safePage * safePageSize };
}
