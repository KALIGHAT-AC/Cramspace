import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowLeft, Camera, Coins, Gift, ImagePlus, LoaderCircle, Settings2, Trash2, UserRound, UserX } from 'lucide-react';
import { authAPI } from '../services/api';
import { clearPendingDeletion, readPendingDeletion, savePendingDeletion } from '../services/accountDeletionRecovery.mjs';
import { resolveRewardPage, rewardPaginationForPage } from '../services/rewardPagination.mjs';
import UserAvatar from './UserAvatar';

const sections = [
  { id: 'picture', label: 'Profile Picture', icon: Camera },
  { id: 'delete', label: 'Delete Account', icon: UserX },
  { id: 'rewards', label: 'Leaderboard Rewards', icon: Gift },
];
const REWARD_PAGE_SIZE = 20;

function RewardInbox({ user, onUnreadCountChange, onBalanceChange }) {
  const [items, setItems] = useState([]);
  const [selected, setSelected] = useState(null);
  const [unreadCount, setUnreadCount] = useState(0);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const pageRef = useRef(0);

  const load = useCallback(async (requestedPage) => {
    const pageToLoad = resolveRewardPage(requestedPage, pageRef.current);
    const pagination = rewardPaginationForPage(pageToLoad, REWARD_PAGE_SIZE);
    pageRef.current = pageToLoad;
    setPage(pageToLoad);
    setLoading(true);
    setError('');
    try {
      const response = await authAPI.getMyLeaderboardRewards(pagination.limit, pagination.skip);
      setItems(response.items || []);
      setTotal(response.total || 0);
      setUnreadCount(response.unread_count || 0);
      onUnreadCountChange?.(response.unread_count || 0);
    } catch (loadError) {
      setError(loadError.message || 'Leaderboard rewards could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, [onUnreadCountChange]);

  useEffect(() => {
    if (user && !user.isGuest) load(0);
  }, [user, load]);

  const openReward = async (rewardId) => {
    setBusyId(rewardId);
    setError('');
    setNotice('');
    try {
      const detail = await authAPI.getMyLeaderboardReward(rewardId);
      const read = detail.read_at ? detail : await authAPI.markMyLeaderboardRewardRead(rewardId);
      setSelected(read);
      await load();
    } catch (openError) {
      setError(openError.message || 'This reward could not be opened.');
    } finally {
      setBusyId('');
    }
  };

  const claimReward = async () => {
    if (!selected || selected.status !== 'unclaimed' || busyId) return;
    setBusyId(selected.reward_id);
    setError('');
    setNotice('');
    try {
      const result = await authAPI.claimMyLeaderboardReward(selected.reward_id);
      if (Number.isInteger(result.balance)) onBalanceChange?.(result.balance);
      setNotice(result.already_claimed
        ? `This reward was already claimed. The recorded balance after claim is ${result.balance?.toLocaleString() ?? 'unavailable'}.`
        : `Claimed ${result.amount.toLocaleString()} Cramcoins. Your updated balance is ${result.balance.toLocaleString()}.`);
      const detail = await authAPI.getMyLeaderboardReward(selected.reward_id);
      setSelected(detail);
      await load();
    } catch (claimError) {
      setError(claimError.message || 'The reward could not be claimed. Check its status and try again.');
    } finally {
      setBusyId('');
    }
  };

  const dateText = (value) => value ? new Date(value).toLocaleString() : 'Unavailable';

  if (user?.isGuest) return <div><h2 className="text-xl font-semibold">Leaderboard Rewards</h2><p className="mt-2 text-sm text-slate-400">Sign in to view and claim rewards.</p></div>;

  return <div>
    <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div><h2 className="text-xl font-semibold">Leaderboard Rewards</h2><p className="mt-1 text-sm text-slate-400">Weekly, monthly, and yearly ranking rewards are delivered here. Unclaimed rewards remain available.</p></div>
      <button type="button" onClick={() => load()} disabled={loading} className="rounded-lg border border-emerald-800 px-3 py-2 text-sm text-emerald-100 hover:bg-emerald-950/50 disabled:opacity-50">Refresh</button>
    </div>
    <p className="mb-4 text-sm text-slate-400" aria-live="polite">{unreadCount} unread reward{unreadCount === 1 ? '' : 's'}</p>
    {error && <p role="alert" className="mb-4 rounded-lg border border-rose-800 bg-rose-950/30 p-3 text-sm text-rose-200">{error}</p>}
    {notice && <p role="status" className="mb-4 rounded-lg border border-emerald-800 bg-emerald-950/30 p-3 text-sm text-emerald-200">{notice}</p>}
    <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div className="space-y-2">
        {loading && <p role="status" className="py-4 text-sm text-slate-400">Loading rewards…</p>}
        {!loading && items.length === 0 && !error && <p className="rounded-xl border border-slate-800 p-4 text-sm text-slate-400">No leaderboard rewards have been issued yet.</p>}
        {items.map((item) => <button key={item.reward_id} type="button" onClick={() => openReward(item.reward_id)} disabled={Boolean(busyId)} className={`w-full rounded-xl border p-4 text-left transition ${selected?.reward_id === item.reward_id ? 'border-emerald-500 bg-emerald-950/30' : 'border-slate-800 bg-black/20 hover:border-slate-600'}`}>
          <span className="flex items-start justify-between gap-3"><span><span className="block font-semibold capitalize">{item.period_type} ranking reward</span><span className="mt-1 block text-sm text-slate-400">Rank #{item.final_rank} · {item.amount.toLocaleString()} Cramcoins</span></span><span className="rounded-full bg-slate-800 px-2.5 py-1 text-xs capitalize text-slate-200">{item.status}</span></span>
          {!item.read_at && <span className="mt-2 inline-block text-xs font-semibold text-emerald-300">Unread</span>}
        </button>)}
        {total > REWARD_PAGE_SIZE && <div className="flex items-center justify-between pt-2 text-sm text-slate-400"><button type="button" disabled={page === 0 || loading} onClick={() => load(page - 1)} className="rounded-lg border border-slate-700 px-3 py-2 disabled:opacity-40">Previous</button><span>{page + 1} / {Math.ceil(total / REWARD_PAGE_SIZE)}</span><button type="button" disabled={(page + 1) * REWARD_PAGE_SIZE >= total || loading} onClick={() => load(page + 1)} className="rounded-lg border border-slate-700 px-3 py-2 disabled:opacity-40">Next</button></div>}
      </div>
      <div className="min-h-48 rounded-xl border border-slate-800 bg-black/20 p-5">
        {selected ? <>
          <div className="flex items-center gap-2 text-emerald-300"><Gift className="h-5 w-5" /><span className="font-semibold capitalize">{selected.period_type} reward details</span></div>
          <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
            <dt className="text-slate-500">Final rank</dt><dd>#{selected.final_rank}</dd>
            <dt className="text-slate-500">Reward</dt><dd className="font-semibold text-emerald-300">{selected.amount.toLocaleString()} Cramcoins</dd>
            <dt className="text-slate-500">Period</dt><dd>{dateText(selected.period_start)} – {dateText(selected.period_end)}</dd>
            <dt className="text-slate-500">Issued</dt><dd>{dateText(selected.issued_at)}</dd>
            <dt className="text-slate-500">Status</dt><dd className="capitalize">{selected.status}</dd>
            {selected.claimed_at && <><dt className="text-slate-500">Claimed</dt><dd>{dateText(selected.claimed_at)}</dd></>}
          </dl>
          {selected.status === 'unclaimed' ? <button type="button" onClick={claimReward} disabled={Boolean(busyId)} className="mt-5 inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-4 py-2.5 text-sm font-bold text-slate-950 hover:bg-emerald-400 disabled:opacity-50">{busyId === selected.reward_id ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Coins className="h-4 w-4" />}Claim {selected.amount.toLocaleString()} Cramcoins</button> : <p className="mt-5 text-sm text-slate-400">This reward has already been claimed.</p>}
        </> : <p className="py-8 text-sm text-slate-500">Open a reward to inspect its period and claim status.</p>}
      </div>
    </div>
  </div>;
}

export default function SettingsPage({ user, onBack, onProfilePictureChange, onAccountDeleted, onCramcoinBalanceChange, rewardUnreadCount = 0, onRewardUnreadCountChange, recoverDeletion = false }) {
  const [section, setSection] = useState(recoverDeletion ? 'delete' : 'picture');
  const [selectedFile, setSelectedFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const fileRef = useRef(null);
  const [previewUrl, setPreviewUrl] = useState('');
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [deletePassword, setDeletePassword] = useState('');
  const [deleteConfirmation, setDeleteConfirmation] = useState('');
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const deleteRequestKey = useRef(null);
  const [hasPendingDeletion, setHasPendingDeletion] = useState(false);

  useEffect(() => {
    deleteRequestKey.current = null;
    setHasPendingDeletion(false);
    const storedKey = readPendingDeletion(window.sessionStorage, user?.id || user?._id);
    if (storedKey) {
      deleteRequestKey.current = storedKey;
      setHasPendingDeletion(true);
    }
  }, [user?.id, user?._id]);

  useEffect(() => {
    if (!selectedFile) { setPreviewUrl(''); return undefined; }
    const url = URL.createObjectURL(selectedFile);
    setPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [selectedFile]);

  const chooseFile = (file) => {
    setError('');
    setNotice('');
    setProgress(0);
    setSelectedFile(file || null);
  };

  const uploadPicture = async () => {
    if (!selectedFile || busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await authAPI.uploadProfilePicture(selectedFile, (event) => {
        if (event.total) setProgress(Math.round((event.loaded / event.total) * 100));
      });
      onProfilePictureChange?.(result.profile_picture_url || null);
      setSelectedFile(null);
      setProgress(100);
      setNotice('Your profile picture has been saved.');
    } catch (uploadError) {
      setError(uploadError.message || 'The picture could not be uploaded. Please try again.');
    } finally {
      setBusy(false);
    }
  };

  const removePicture = async () => {
    if (busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await authAPI.removeProfilePicture();
      onProfilePictureChange?.(null);
      setSelectedFile(null);
      setProgress(0);
      setNotice('Your profile picture was removed. Your initials are shown again.');
    } catch (removeError) {
      setError(removeError.message || 'The picture could not be removed. Please try again.');
    } finally {
      setBusy(false);
    }
  };

  const deleteAccount = async (event) => {
    event.preventDefault();
    if (deleteBusy || deleteConfirmation !== 'DELETE MY ACCOUNT' || !deletePassword) return;
    setDeleteBusy(true);
    setDeleteError('');
    // Store only the request UUID and account identity, never the password.
    // A refresh can then retry the identical operation after reauthentication.
    deleteRequestKey.current ||= window.crypto.randomUUID();
    try {
      savePendingDeletion(window.sessionStorage, user?.id || user?._id, deleteRequestKey.current);
    } catch {
      deleteRequestKey.current = null;
      setDeleteError('This browser could not preserve the deletion request safely. Please enable session storage and try again.');
      setDeleteBusy(false);
      return;
    }
    try {
      await authAPI.deleteCurrentAccount({
        password: deletePassword,
        confirmation: deleteConfirmation,
        idempotency_key: deleteRequestKey.current,
      });
      clearPendingDeletion(window.sessionStorage);
      deleteRequestKey.current = null;
      setHasPendingDeletion(false);
      setDeletePassword('');
      onAccountDeleted?.();
    } catch (requestError) {
      const message = requestError.message || 'The account could not be deleted.';
      if (requestError.status === 409 || requestError.status === 422) {
        clearPendingDeletion(window.sessionStorage);
        deleteRequestKey.current = null;
        setHasPendingDeletion(false);
      }
      setDeleteError(!requestError.status || requestError.status >= 500
        ? `${message} The result may be uncertain. Retry with this same account and request; the saved request key will be reused.`
        : requestError.status === 401
          ? `${message} Your session may have expired. Sign in again as this account, then retry so the original request key can be checked.`
          : message);
      setDeleteBusy(false);
    }
  };

  const displayedPicture = previewUrl || user?.profilePictureUrl || user?.profile_picture_url;
  const displayName = user?.inGameName || user?.in_game_name || 'Learner';

  return (
    <main className="min-h-[calc(100vh-72px)] bg-gradient-to-br from-green-950 via-slate-950 to-black px-4 py-6 text-white sm:px-6 lg:py-10" data-testid="settings-page">
      <div className="mx-auto max-w-6xl">
        <div className="mb-6 flex items-center gap-3">
          <button type="button" onClick={onBack} className="rounded-lg p-2 text-slate-300 hover:bg-white/10 hover:text-white" aria-label="Back to dashboard">
            <ArrowLeft className="h-5 w-5" />
          </button>
          <div>
            <p className="text-sm text-emerald-300">Account</p>
            <h1 className="text-2xl font-bold sm:text-3xl">Settings &amp; Messages</h1>
          </div>
        </div>

        <div className="grid gap-5 md:grid-cols-[230px_minmax(0,1fr)]">
          <nav aria-label="Settings sections" className="h-fit rounded-2xl border border-emerald-900/70 bg-slate-950/70 p-2">
            {sections.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                type="button"
                onClick={() => { setSection(id); setError(''); }}
                aria-current={section === id ? 'page' : undefined}
                className={`flex w-full items-center gap-3 rounded-xl px-3 py-3 text-left text-sm font-medium transition ${section === id ? 'bg-emerald-500/15 text-emerald-200' : 'text-slate-300 hover:bg-white/5 hover:text-white'}`}
              >
                {React.createElement(Icon, { className: 'h-4 w-4 shrink-0' })}
                <span>{label}</span>
                {id === 'rewards' && rewardUnreadCount > 0 && <span className="ml-auto rounded-full bg-emerald-500 px-2 py-0.5 text-xs font-bold text-slate-950">{rewardUnreadCount}</span>}
              </button>
            ))}
          </nav>

          <section className="min-w-0 rounded-2xl border border-emerald-900/70 bg-slate-950/70 p-5 shadow-xl sm:p-8" aria-live="polite">
            {section === 'picture' ? user?.isGuest ? (
              <div className="max-w-xl py-4">
                <div className="mb-5 inline-flex rounded-xl bg-slate-800 p-3 text-slate-300"><UserRound className="h-5 w-5" /></div>
                <h2 className="text-xl font-semibold">Profile Picture</h2>
                <p className="mt-2 text-sm leading-6 text-slate-400">Sign in to an account to save a profile picture. Guest changes are not stored.</p>
              </div>
            ) : (
              <>
                <div className="mb-6 flex items-center gap-3">
                  <div className="rounded-xl bg-emerald-500/10 p-3 text-emerald-300"><Settings2 className="h-5 w-5" /></div>
                  <div><h2 className="text-xl font-semibold">Profile Picture</h2><p className="text-sm text-slate-400">Choose a picture that will appear across CramSpace.</p></div>
                </div>

                <div className="flex flex-col gap-6 sm:flex-row sm:items-center">
                  <UserAvatar
                    className="h-28 w-28 shrink-0 ring-2 ring-emerald-500/40"
                    name={displayName}
                    profilePictureUrl={displayedPicture}
                    fallbackClassName="bg-gradient-to-br from-green-500 to-green-800 text-3xl font-bold text-white"
                  />
                  <div className="min-w-0">
                    <p className="font-medium">{displayName}</p>
                    <p className="mt-1 break-all text-sm text-slate-400">{user?.email}</p>
                    <p className="mt-3 max-w-xl text-sm text-slate-400">Upload a JPEG, PNG, or WebP image up to 5 MB. The image will be checked by the server before it is saved.</p>
                  </div>
                </div>

                <input
                  ref={fileRef}
                  type="file"
                  accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp"
                  className="sr-only"
                  disabled={busy}
                  onChange={(event) => { chooseFile(event.target.files?.[0]); event.target.value = ''; }}
                  aria-label="Choose profile picture"
                />
                <div className="mt-7 flex flex-wrap gap-3">
                  <button type="button" disabled={busy} onClick={() => fileRef.current?.click()} className="inline-flex items-center gap-2 rounded-lg border border-emerald-700 px-4 py-2.5 text-sm font-semibold text-emerald-100 hover:bg-emerald-900/40 disabled:cursor-not-allowed disabled:opacity-50">
                    <ImagePlus className="h-4 w-4" />{user?.profilePictureUrl || user?.profile_picture_url ? 'Choose replacement' : 'Choose image'}
                  </button>
                  {selectedFile && <button type="button" disabled={busy} onClick={uploadPicture} className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-4 py-2.5 text-sm font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50">
                    {busy ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Camera className="h-4 w-4" />}
                    {busy ? `Uploading ${progress}%` : 'Save picture'}
                  </button>}
                  {(user?.profilePictureUrl || user?.profile_picture_url) && <button type="button" disabled={busy} onClick={removePicture} className="inline-flex items-center gap-2 rounded-lg border border-rose-900/70 px-4 py-2.5 text-sm font-semibold text-rose-200 hover:bg-rose-950/50 disabled:opacity-50">
                    {busy ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Trash2 className="h-4 w-4" />}Remove picture
                  </button>}
                </div>

                {busy && <div className="mt-4" role="status"><div className="mb-1 flex justify-between text-xs text-slate-400"><span>Uploading image</span><span>{progress}%</span></div><div className="h-2 overflow-hidden rounded-full bg-slate-800"><div className="h-full rounded-full bg-emerald-400 transition-all" style={{ width: `${progress}%` }} /></div></div>}
                {error && <p role="alert" className="mt-4 rounded-lg border border-rose-800 bg-rose-950/30 p-3 text-sm text-rose-200">{error}</p>}
                {notice && <p role="status" className="mt-4 rounded-lg border border-emerald-800 bg-emerald-950/30 p-3 text-sm text-emerald-200">{notice}</p>}
                {selectedFile && <p className="mt-3 break-all text-xs text-slate-500">Preview selected: {selectedFile.name}</p>}
              </>
            ) : section === 'delete' ? (
              <div className="max-w-xl py-4">
                <div className="mb-5 inline-flex rounded-xl bg-rose-500/10 p-3 text-rose-300"><UserX className="h-5 w-5" /></div>
                <h2 className="text-xl font-semibold">Delete Account</h2>
                {user?.isGuest ? (
                  <p className="mt-2 text-sm leading-6 text-slate-400">Guest sessions do not have a saved account to delete.</p>
                ) : (
                  <>
                    <p className="mt-2 text-sm leading-6 text-slate-300">Deleting your account is permanent. Your login and personal learning data, including quiz attempts, quest progress, statistics, and chapter access, will be removed. Financial and administrative audit history is retained with your identity anonymized. Cramcoins and access cannot be restored.</p>
                    <div className="mt-5 flex items-start gap-2 rounded-lg border border-amber-800/50 bg-amber-950/20 p-3 text-sm text-amber-100"><Trash2 className="mt-0.5 h-4 w-4 shrink-0" />You will be signed out immediately. This action cannot be undone.</div>
                    {hasPendingDeletion && <p role="status" className="mt-4 text-sm text-amber-200">A previous deletion request may still be processing. Confirm again to safely check its result using the same request key.</p>}
                    <button type="button" onClick={() => { setDeleteError(''); setDeleteDialogOpen(true); }} className="mt-6 inline-flex items-center gap-2 rounded-lg bg-rose-700 px-4 py-2.5 text-sm font-semibold text-white hover:bg-rose-600 focus:outline-none focus:ring-2 focus:ring-rose-400">
                      <UserX className="h-4 w-4" />Delete My Account
                    </button>
                  </>
                )}
              </div>
            ) : <RewardInbox user={user} onUnreadCountChange={onRewardUnreadCountChange} onBalanceChange={onCramcoinBalanceChange} />}
          </section>
        </div>
      </div>
      {deleteDialogOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4" role="presentation">
          <form onSubmit={deleteAccount} role="alertdialog" aria-modal="true" aria-labelledby="delete-account-title" className="w-full max-w-lg rounded-2xl border border-rose-800/70 bg-slate-950 p-6 shadow-2xl sm:p-8">
            <div className="mb-4 inline-flex rounded-xl bg-rose-500/10 p-3 text-rose-300"><UserX className="h-5 w-5" /></div>
            <h2 id="delete-account-title" className="text-xl font-bold">Permanently delete your account?</h2>
            <p className="mt-3 text-sm leading-6 text-slate-300">Your account, personal learning records, and profile picture will be deleted. Retained financial/audit records will be anonymized. You must confirm your password and type the phrase below.</p>
            <label className="mt-5 block text-sm font-medium text-slate-200" htmlFor="delete-account-password">Current password</label>
            <input id="delete-account-password" autoComplete="current-password" type="password" required value={deletePassword} onChange={(event) => setDeletePassword(event.target.value)} disabled={deleteBusy} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2.5 text-white outline-none focus:border-rose-500" />
            <label className="mt-4 block text-sm font-medium text-slate-200" htmlFor="delete-account-confirmation">Type <span className="font-bold text-rose-300">DELETE MY ACCOUNT</span> to confirm</label>
            <input id="delete-account-confirmation" autoComplete="off" value={deleteConfirmation} onChange={(event) => setDeleteConfirmation(event.target.value)} disabled={deleteBusy} className="mt-2 w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2.5 text-white outline-none focus:border-rose-500" />
            {deleteError && <p role="alert" className="mt-4 rounded-lg border border-rose-800 bg-rose-950/30 p-3 text-sm text-rose-200">{deleteError}</p>}
            <div className="mt-6 flex flex-col-reverse justify-end gap-3 sm:flex-row">
              <button type="button" disabled={deleteBusy} onClick={() => { setDeleteDialogOpen(false); setDeletePassword(''); setDeleteConfirmation(''); setDeleteError(''); }} className="rounded-lg border border-slate-700 px-4 py-2.5 text-sm font-semibold text-slate-200 hover:bg-white/5 disabled:opacity-50">Cancel</button>
              <button type="submit" disabled={deleteBusy || deleteConfirmation !== 'DELETE MY ACCOUNT' || !deletePassword} className="inline-flex items-center justify-center gap-2 rounded-lg bg-rose-700 px-4 py-2.5 text-sm font-semibold text-white hover:bg-rose-600 disabled:cursor-not-allowed disabled:opacity-50">
                {deleteBusy && <LoaderCircle className="h-4 w-4 animate-spin" />}{deleteBusy ? 'Deleting account…' : 'Permanently delete account'}
              </button>
            </div>
          </form>
        </div>
      )}
    </main>
  );
}
