export const mergeConfirmedChapterUnlock = (user, chapterId, balance) => {
  const existing = user?.unlockedChapters || user?.unlocked_chapters || [];
  return {
    ...user,
    cramcoins: balance,
    unlockedChapters: [...new Set([...existing, chapterId])],
  };
};

export const isUnlockOutcomeUncertain = (error) => (
  !Number.isInteger(error?.status) || ![400, 401, 404, 422].includes(error.status)
);

export const applyConfirmedChapterUnlock = async ({
  user,
  response,
  chapterId,
  updateUser,
  refreshProfile,
}) => {
  if (response?.chapter_id !== chapterId || !Number.isFinite(response?.balance)) {
    throw new Error('The server response did not confirm the chapter unlock and balance.');
  }

  const confirmedUser = mergeConfirmedChapterUnlock(user, chapterId, response.balance);
  updateUser?.(confirmedUser);
  let refreshedUser = confirmedUser;
  let profileRefreshed = false;

  try {
    if (refreshProfile) {
      const profile = await refreshProfile();
      if (profile) {
        const profileBalance = Number.isFinite(profile.cramcoins) ? profile.cramcoins : response.balance;
        refreshedUser = mergeConfirmedChapterUnlock(profile, chapterId, profileBalance);
        updateUser?.(refreshedUser);
        profileRefreshed = true;
      }
    }
  } catch {
    // The purchase response already confirmed the balance and entitlement.
  }

  return { confirmed: true, user: refreshedUser, profileRefreshed };
};

export const reconcileChapterUnlock = async (error, chapterId, refreshProfile) => {
  if (!isUnlockOutcomeUncertain(error)) return { status: 'definite_failure' };

  try {
    const profile = await refreshProfile();
    if (!profile) return { status: 'unknown' };
    const unlocked = profile.unlockedChapters || profile.unlocked_chapters || [];
    return {
      status: unlocked.includes(chapterId) ? 'confirmed' : 'unconfirmed',
      user: profile,
    };
  } catch {
    return { status: 'unknown' };
  }
};
