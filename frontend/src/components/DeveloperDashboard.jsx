import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft, BookOpen, ChevronLeft, ChevronRight,
  CircleAlert, Coins, FileClock, FileQuestion, LayoutDashboard, LoaderCircle,
  Eye, EyeOff, LogOut, Plus, RefreshCw, Search, ShieldCheck, Trash2, Users, X,
} from 'lucide-react';
import { developerAPI, resolveQuestionImageUrl } from '../services/api';
import { MAX_CRAMCOIN_ADJUSTMENT, validateCramcoinAdjustment } from '../services/cramcoinAdjustment.mjs';
import { toast } from '../hooks/use-toast';

const PAGE_SIZE = 25;
const USER_LEVELS = ['Novice', 'Bronze', 'Silver', 'Gold', 'Platinum', 'Diamond'];
const NAV = [
  ['overview', 'Overview', LayoutDashboard],
  ['users', 'Users', Users],
  ['subjects', 'Subjects', BookOpen],
  ['chapters', 'Chapters', BookOpen],
  ['questions', 'Questions', FileQuestion],
  ['audit', 'Audit history', FileClock],
];

const newKey = () => {
  if (!globalThis.crypto?.randomUUID) throw new Error('Secure UUID generation is unavailable in this browser.');
  return globalThis.crypto.randomUUID();
};
const dateText = (value) => value ? new Date(value).toLocaleString() : 'Unavailable';
const valueText = (value, suffix = '') => value === null || value === undefined || value === '' ? 'Unavailable' : `${value}${suffix}`;
const isAmbiguous = (error) => !error?.status || error.status >= 500;

function Card({ children, className = '' }) {
  return <section className={`rounded-2xl border border-emerald-900/40 bg-slate-950/70 p-5 shadow-lg ${className}`}>{children}</section>;
}

function SectionTitle({ eyebrow, title, description, actions }) {
  return <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
    <div><p className="text-xs font-bold uppercase tracking-[0.2em] text-emerald-400">{eyebrow}</p><h1 className="mt-1 text-2xl font-bold text-white sm:text-3xl">{title}</h1>{description && <p className="mt-2 max-w-3xl text-sm text-slate-400">{description}</p>}</div>
    {actions}
  </div>;
}

function Field({ label, children, className = '' }) {
  return <label className={`block space-y-1.5 text-sm text-slate-300 ${className}`}><span>{label}</span>{children}</label>;
}

const inputClass = 'w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-white outline-none transition focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20';
const buttonClass = 'inline-flex items-center justify-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50';
const secondaryClass = 'inline-flex items-center justify-center gap-2 rounded-lg border border-slate-700 px-4 py-2 text-sm font-semibold text-slate-200 transition hover:border-emerald-600 hover:text-white disabled:cursor-not-allowed disabled:opacity-50';

function StatusPill({ children, positive = false }) {
  return <span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-semibold ${positive ? 'bg-emerald-500/15 text-emerald-300' : 'bg-slate-700/70 text-slate-300'}`}>{children}</span>;
}

function DataTable({ headers, children, empty, loading, colSpan }) {
  if (loading) return <div className="flex items-center gap-2 py-10 text-sm text-slate-400"><LoaderCircle className="h-4 w-4 animate-spin" />Loading records…</div>;
  const hasNoRows = children === null || children === undefined || Array.isArray(children) && children.length === 0;
  return <div className="overflow-x-auto"><table className="w-full min-w-[720px] border-collapse text-left text-sm"><thead><tr>{headers.map((header) => <th key={header} className="border-b border-slate-800 px-3 py-3 text-xs font-semibold uppercase tracking-wide text-slate-500">{header}</th>)}</tr></thead><tbody>{hasNoRows ? <tr><td colSpan={colSpan || headers.length} className="px-3 py-10 text-center text-slate-500">{empty || 'No records found.'}</td></tr> : children}</tbody></table></div>;
}

function Pager({ page, total, limit, onPage }) {
  const pages = Math.max(1, Math.ceil((total || 0) / limit));
  return <div className="mt-4 flex items-center justify-between text-sm text-slate-400"><span>{total ?? 0} records · Page {page} of {pages}</span><div className="flex gap-2"><button className={secondaryClass} disabled={page <= 1} onClick={() => onPage(page - 1)}><ChevronLeft className="h-4 w-4" />Previous</button><button className={secondaryClass} disabled={page >= pages} onClick={() => onPage(page + 1)}>Next<ChevronRight className="h-4 w-4" /></button></div></div>;
}

function ConfirmDialog({ title, children, onCancel, onConfirm, busy, confirmText = 'Confirm' }) {
  return <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/75 p-4" role="presentation">
    <div role="dialog" aria-modal="true" aria-labelledby="developer-confirm-title" className="w-full max-w-lg rounded-2xl border border-emerald-800/60 bg-slate-950 p-6 shadow-2xl">
      <div className="flex items-start justify-between gap-4"><h2 id="developer-confirm-title" className="text-xl font-bold text-white">{title}</h2><button aria-label="Close confirmation" className="text-slate-400 hover:text-white" onClick={onCancel}><X className="h-5 w-5" /></button></div>
      <div className="mt-4 text-sm leading-6 text-slate-300">{children}</div>
      <div className="mt-6 flex justify-end gap-3"><button className={secondaryClass} disabled={busy} onClick={onCancel}>Cancel</button><button className={buttonClass} disabled={busy} onClick={onConfirm}>{busy && <LoaderCircle className="h-4 w-4 animate-spin" />}{confirmText}</button></div>
    </div>
  </div>;
}

function DeleteAccountDialog({ account, busy, blocked, onCancel, onConfirm, setPageError }) {
  const [reason, setReason] = useState('');
  const [typedUsername, setTypedUsername] = useState('');
  const canConfirm = typeof account.username === 'string'
    && account.username.length > 0
    && typedUsername === account.username
    && reason.trim().length >= 10
    && !busy && !blocked;
  const submit = () => {
    if (!canConfirm) return;
    try {
      onConfirm({ reason: reason.trim(), idempotency_key: newKey() });
    } catch (error) {
      setPageError(error.message || 'A secure deletion request could not be prepared.');
    }
  };
  return <div className="fixed inset-0 z-[110] flex items-center justify-center overflow-y-auto bg-black/80 p-4" role="presentation">
    <div role="dialog" aria-modal="true" aria-labelledby="delete-account-title" className="my-6 w-full max-w-xl rounded-2xl border border-rose-800/70 bg-slate-950 p-6 shadow-2xl">
      <div className="flex items-start justify-between gap-4"><div><p className="text-xs font-bold uppercase tracking-widest text-rose-300">Permanent action</p><h2 id="delete-account-title" className="mt-1 text-xl font-bold text-white">Delete student account</h2></div><button aria-label="Close deletion dialog" className="text-slate-400 hover:text-white" disabled={busy} onClick={onCancel}><X className="h-5 w-5" /></button></div>
      <div className="mt-4 space-y-3 text-sm leading-6 text-slate-300">
        <p>This permanently deletes <strong className="text-white">{account.username || 'Unavailable'}</strong> and its personal learning data. The action cannot be undone.</p>
        <p>User ID: <span className="break-all font-mono text-xs text-slate-400">{account.id}</span></p>
        <p>Associated profile, statistics, daily quest state, and quiz attempts will be removed. Financial and access audit history will be retained with an opaque deletion reference.</p>
      </div>
      <div className="mt-5 space-y-4">
        <Field label="Deletion reason (required, at least 10 characters)"><textarea className={inputClass} rows="3" maxLength="500" value={reason} onChange={(event) => setReason(event.target.value)} /></Field>
        <Field label={`Type the exact username: ${account.username || 'Unavailable'}`}><input className={inputClass} autoComplete="off" value={typedUsername} onChange={(event) => setTypedUsername(event.target.value)} /></Field>
      </div>
      <div className="mt-6 flex flex-wrap justify-end gap-3"><button className={secondaryClass} disabled={busy} onClick={onCancel}>Cancel</button><button className="inline-flex items-center justify-center gap-2 rounded-lg border border-rose-700 bg-rose-950 px-4 py-2 text-sm font-semibold text-rose-100 hover:bg-rose-900 disabled:cursor-not-allowed disabled:opacity-50" disabled={!canConfirm} onClick={submit}>{busy && <LoaderCircle className="h-4 w-4 animate-spin" />}Delete account permanently</button></div>
    </div>
  </div>;
}

function LevelAdjustmentDialog({ account, busy, blocked, onCancel, onConfirm, setPageError }) {
  const [targetLevel, setTargetLevel] = useState(account.level || 'Novice');
  const [reason, setReason] = useState('');
  const submit = () => {
    if (reason.trim().length < 10) { setPageError('Enter a reason with at least 10 non-whitespace characters.'); return; }
    try {
      onConfirm({ target_level: targetLevel, reason: reason.trim(), idempotency_key: newKey() });
    } catch (error) {
      setPageError(error.message || 'A secure level adjustment request could not be prepared.');
    }
  };
  return <div className="fixed inset-0 z-[110] flex items-center justify-center overflow-y-auto bg-black/80 p-4" role="presentation">
    <div role="dialog" aria-modal="true" aria-labelledby="level-adjustment-title" className="my-6 w-full max-w-xl rounded-2xl border border-amber-800/70 bg-slate-950 p-6 shadow-2xl">
      <div className="flex items-start justify-between gap-4"><div><p className="text-xs font-bold uppercase tracking-widest text-amber-300">Progression management</p><h2 id="level-adjustment-title" className="mt-1 text-xl font-bold text-white">Change user level</h2></div><button aria-label="Close level adjustment dialog" className="text-slate-400 hover:text-white" disabled={busy} onClick={onCancel}><X className="h-5 w-5" /></button></div>
      <div className="mt-4 space-y-2 text-sm text-slate-300"><p>Account: <strong className="text-white">{account.username || 'Unavailable'}</strong></p><p className="break-all font-mono text-xs text-slate-500">{account.id}</p><p>Current level: <strong className="text-amber-200">{account.level || 'Novice'}</strong>. The assigned level becomes the new baseline; future gameplay rewards can advance it.</p></div>
      <div className="mt-5 space-y-4"><Field label="New level"><select className={inputClass} value={targetLevel} onChange={(event) => setTargetLevel(event.target.value)}>{USER_LEVELS.map((level) => <option key={level} value={level}>{level}</option>)}</select></Field><Field label="Reason (required, at least 10 characters)"><textarea className={inputClass} rows="3" maxLength="500" value={reason} onChange={(event) => setReason(event.target.value)} /></Field></div>
      <div className="mt-6 flex flex-wrap justify-end gap-3"><button className={secondaryClass} disabled={busy} onClick={onCancel}>Cancel</button><button className="inline-flex items-center justify-center gap-2 rounded-lg border border-amber-700 bg-amber-950 px-4 py-2 text-sm font-semibold text-amber-100 hover:bg-amber-900 disabled:cursor-not-allowed disabled:opacity-50" disabled={busy || blocked || reason.trim().length < 10} onClick={submit}>{busy && <LoaderCircle className="h-4 w-4 animate-spin" />}Confirm level change</button></div>
    </div>
  </div>;
}

function CreateUserDialog({ busy, blocked, onCancel, onConfirm, setPageError }) {
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [reviewing, setReviewing] = useState(false);

  const validate = () => {
    if (username.trim().length < 3 || username.trim().length > 20) return 'Username must be 3 to 20 characters.';
    if (email.trim() && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) return 'Enter a valid email address.';
    if (password.length < 6 || password.length > 50) return 'Password must be 6 to 50 characters.';
    if (password !== confirmPassword) return 'Passwords do not match.';
    return '';
  };

  const review = () => {
    const error = validate();
    if (error) { setPageError(error); return; }
    setPageError('');
    setReviewing(true);
  };

  const create = () => {
    const error = validate();
    if (error) { setPageError(error); setReviewing(false); return; }
    try {
      onConfirm({ username: username.trim(), ...(email.trim() ? { email: email.trim() } : {}), password, idempotency_key: newKey() });
    } catch (caught) {
      setPageError(caught.message || 'A secure account creation request could not be prepared.');
    }
  };

  return <div className="fixed inset-0 z-[110] flex items-center justify-center overflow-y-auto bg-black/80 p-4" role="presentation">
    <div role="dialog" aria-modal="true" aria-labelledby="create-user-title" className="my-6 w-full max-w-xl rounded-2xl border border-emerald-800/70 bg-slate-950 p-6 shadow-2xl">
      <div className="flex items-start justify-between gap-4"><div><p className="text-xs font-bold uppercase tracking-widest text-emerald-300">User provisioning</p><h2 id="create-user-title" className="mt-1 text-xl font-bold text-white">Add new user</h2></div><button aria-label="Close user creation" className="text-slate-400 hover:text-white" disabled={busy || blocked} onClick={onCancel}><X className="h-5 w-5" /></button></div>
      {!reviewing ? <div className="mt-5 space-y-4">
        <Field label="Username (3–20 characters)"><input className={inputClass} autoComplete="off" maxLength="20" value={username} onChange={(event) => setUsername(event.target.value)} /></Field>
        <Field label="Email address (optional for internal accounts)"><input className={inputClass} type="email" autoComplete="off" maxLength="254" value={email} onChange={(event) => setEmail(event.target.value)} /></Field>
        <Field label="Password (6–50 characters)"><div className="relative"><input className={`${inputClass} pr-11`} type={showPassword ? 'text' : 'password'} autoComplete="new-password" maxLength="50" value={password} onChange={(event) => setPassword(event.target.value)} /><button type="button" aria-label={showPassword ? 'Hide password' : 'Show password'} className="absolute right-3 top-2.5 text-slate-400 hover:text-white" onClick={() => setShowPassword((visible) => !visible)}>{showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}</button></div></Field>
        <Field label="Confirm password"><input className={inputClass} type={showPassword ? 'text' : 'password'} autoComplete="new-password" maxLength="50" value={confirmPassword} onChange={(event) => setConfirmPassword(event.target.value)} /></Field>
        <p className="text-xs text-amber-200">Any supplied email remains unverified. Leave it blank for internal provisioning; the server assigns a non-deliverable identifier.</p>
      </div> : <div className="mt-5 space-y-3 text-sm text-slate-300"><p>Confirm creation of this account:</p><div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4"><p><strong className="text-white">Username:</strong> {username.trim()}</p><p className="mt-1 break-all"><strong className="text-white">Email identifier:</strong> {email.trim() || 'Generated by the server for internal provisioning'}</p><p className="mt-2 text-amber-200">Email verification status: Unverified</p></div><p>The account will receive the standard starting balance and progression defaults.</p></div>}
      <div className="mt-6 flex flex-wrap justify-end gap-3"><button className={secondaryClass} disabled={busy} onClick={() => reviewing ? setReviewing(false) : onCancel()}>{reviewing ? 'Back' : 'Cancel'}</button>{reviewing ? <button className={buttonClass} disabled={busy || blocked} onClick={create}>{busy && <LoaderCircle className="h-4 w-4 animate-spin" />}Create user</button> : <button className={buttonClass} disabled={busy || blocked} onClick={review}>Review account</button>}</div>
    </div>
  </div>;
}

function MutationNotice({ uncertain, onRetry, busy }) {
  if (!uncertain) return null;
  return <div className="mb-5 rounded-xl border border-amber-500/50 bg-amber-950/30 p-4 text-sm text-amber-100">
    <div className="flex gap-3"><CircleAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-300" /><div className="flex-1"><p className="font-semibold">{uncertain.label}: outcome not confirmed</p><p className="mt-1 text-amber-100/80">The server response was interrupted. Do not submit a new operation. You can retry the exact same request with its original idempotency key.</p><p className="mt-2 break-all font-mono text-xs text-amber-200/80">Request key: {uncertain.payload.idempotency_key}</p><button className="mt-3 rounded-md border border-amber-400/50 px-3 py-1.5 font-semibold hover:bg-amber-400/10 disabled:opacity-50" disabled={busy} onClick={onRetry}>Retry same request</button></div></div>
  </div>;
}

export default function DeveloperDashboard({ user, onReturnToStudent, onLogout, onRefreshProfile }) {
  const [authorized, setAuthorized] = useState(false);
  const [authState, setAuthState] = useState('checking');
  const [section, setSection] = useState('overview');
  const [selectedUserId, setSelectedUserId] = useState(null);
  const [deletionTarget, setDeletionTarget] = useState(null);
  const [levelTarget, setLevelTarget] = useState(null);
  const [createUserOpen, setCreateUserOpen] = useState(false);
  const [userTab, setUserTab] = useState('account');
  const [directory, setDirectory] = useState({ items: [], total: 0 });
  const [subjects, setSubjects] = useState({ items: [], total: 0 });
  const [chapters, setChapters] = useState({ items: [], total: 0 });
  const [questions, setQuestions] = useState({ items: [], total: 0 });
  const [overview, setOverview] = useState(null);
  const [userDetail, setUserDetail] = useState(null);
  const [userQuiz, setUserQuiz] = useState({ items: [], total: 0 });
  const [userCoins, setUserCoins] = useState({ items: [], history_completeness: null });
  const [adjustmentHistory, setAdjustmentHistory] = useState({ items: [] });
  const [userAccessHistory, setUserAccessHistory] = useState({ items: [], total: 0 });
  const [directoryPage, setDirectoryPage] = useState(1);
  const [historyPage, setHistoryPage] = useState(1);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [sortBy, setSortBy] = useState('created_at');
  const [questionFilters, setQuestionFilters] = useState({ search: '', subject_id: '', chapter_id: '', difficulty: '', active: '' });
  const [loading, setLoading] = useState(false);
  const [pageError, setPageError] = useState('');
  const [mutationBusy, setMutationBusy] = useState(false);
  const [uncertainMutation, setUncertainMutation] = useState(null);
  const [confirm, setConfirm] = useState(null);
  const [form, setForm] = useState(null);
  const [selectedQuestion, setSelectedQuestion] = useState(null);
  const [questionVersions, setQuestionVersions] = useState(null);
  const [questionSearchPage, setQuestionSearchPage] = useState(1);
  const [adjustment, setAdjustment] = useState({ operation: 'add', amount: '', reason: '' });
  const [grantForm, setGrantForm] = useState({ chapter_id: '', reason: '' });
  const [accessReason, setAccessReason] = useState('');
  const [subjectPage, setSubjectPage] = useState(1);
  const [chapterPage, setChapterPage] = useState(1);
  const pageRequestId = useRef(0);
  const userRequestId = useRef(0);

  const refreshUserRecords = useCallback(async (id) => {
    const requestId = ++userRequestId.current;
    const [detail, quiz, coins, access, adjustments, chapterData] = await Promise.allSettled([
      developerAPI.getUser(id),
      developerAPI.getQuizHistory(id, { limit: PAGE_SIZE, skip: (historyPage - 1) * PAGE_SIZE }),
      developerAPI.getCramcoinHistory(id, { limit: PAGE_SIZE, skip: (historyPage - 1) * PAGE_SIZE }),
      developerAPI.getChapterAccessHistory(id, { limit: PAGE_SIZE, skip: (historyPage - 1) * PAGE_SIZE }),
      developerAPI.getCramcoinAdjustments(id, { limit: PAGE_SIZE, skip: (historyPage - 1) * PAGE_SIZE }),
      developerAPI.listChapters({ limit: 200, skip: 0 }),
    ]);
    if (requestId !== userRequestId.current) return;
    if (detail.status === 'fulfilled') setUserDetail(detail.value);
    else throw detail.reason;
    setUserQuiz(quiz.status === 'fulfilled' ? quiz.value : { items: [], total: 0, error: quiz.reason?.message });
    setUserCoins(coins.status === 'fulfilled' ? coins.value : { items: [], error: coins.reason?.message });
    setUserAccessHistory(access.status === 'fulfilled' ? access.value : { items: [], total: 0, error: access.reason?.message });
    setAdjustmentHistory(adjustments.status === 'fulfilled' ? adjustments.value : { items: [], error: adjustments.reason?.message });
    if (chapterData.status === 'fulfilled') setChapters(chapterData.value);
  }, [historyPage]);

  useEffect(() => {
    let alive = true;
    developerAPI.verify().then(() => {
      if (alive) { setAuthorized(true); setAuthState('authorized'); }
    }).catch((error) => {
      if (!alive) return;
      setAuthorized(false);
      setAuthState(error.status === 403 ? 'denied' : 'unavailable');
    });
    return () => { alive = false; };
  }, []);

  const loadDirectory = useCallback(async (requestId = pageRequestId.current) => {
    const response = await developerAPI.listUsers({
      limit: PAGE_SIZE, skip: (directoryPage - 1) * PAGE_SIZE,
      search: search.trim() || undefined,
      is_active: statusFilter === '' ? undefined : statusFilter === 'active',
      sort_by: sortBy, sort_order: sortBy === 'username' ? 'asc' : 'desc',
    });
    if (requestId === pageRequestId.current) setDirectory(response);
  }, [directoryPage, search, statusFilter, sortBy]);

  const loadSubjects = useCallback(async (requestId = pageRequestId.current) => {
    const response = await developerAPI.listSubjects({ limit: 100, skip: (subjectPage - 1) * 100 });
    if (requestId === pageRequestId.current) setSubjects(response);
    return response;
  }, [subjectPage]);
  const loadChapters = useCallback(async (requestId = pageRequestId.current) => {
    const response = await developerAPI.listChapters({ limit: 200, skip: (chapterPage - 1) * 200 });
    if (requestId === pageRequestId.current) setChapters(response);
    return response;
  }, [chapterPage]);
  const loadQuestions = useCallback(async (requestId = pageRequestId.current) => {
    const filters = questionFilters;
    const response = await developerAPI.listQuestions({
      limit: PAGE_SIZE, skip: (questionSearchPage - 1) * PAGE_SIZE,
      search: filters.search.trim() || undefined, subject_id: filters.subject_id || undefined,
      chapter_id: filters.chapter_id || undefined, difficulty: filters.difficulty || undefined,
      is_active: filters.active === '' ? undefined : filters.active === 'active',
    });
    if (requestId === pageRequestId.current) setQuestions(response);
  }, [questionFilters, questionSearchPage]);

  useEffect(() => {
    if (!authorized) return;
    let alive = true;
    const requestId = ++pageRequestId.current;
    setLoading(true); setPageError('');
    const request = section === 'users' ? loadDirectory(requestId)
      : section === 'subjects' ? loadSubjects(requestId)
        : section === 'chapters' ? Promise.all([loadSubjects(requestId), loadChapters(requestId)])
          : section === 'questions' ? Promise.all([loadSubjects(requestId), loadChapters(requestId), loadQuestions(requestId)])
            : section === 'overview'
              ? Promise.all([
                developerAPI.listUsers({ limit: 5, skip: 0, sort_by: 'created_at', sort_order: 'desc' }),
                developerAPI.listSubjects({ limit: 100, skip: 0 }),
                developerAPI.listChapters({ limit: 200, skip: 0 }),
              ]).then(([users, subjectData, chapterData]) => { if (requestId === pageRequestId.current) { setOverview({ users, subjectData, chapterData }); setSubjects(subjectData); setChapters(chapterData); } })
              : Promise.resolve();
    request.catch((error) => { if (alive) setPageError(error.message || 'The requested data could not be loaded.'); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; if (pageRequestId.current === requestId) pageRequestId.current += 1; };
  }, [authorized, section, loadDirectory, loadSubjects, loadChapters, loadQuestions]);

  useEffect(() => {
    if (!authorized || !selectedUserId) return;
    let alive = true;
    setLoading(true); setPageError('');
    refreshUserRecords(selectedUserId)
      .catch((error) => { if (alive) setPageError(error.message || 'User details could not be loaded.'); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; userRequestId.current += 1; };
  }, [authorized, selectedUserId, refreshUserRecords]);

  const runMutation = async (label, payload, request, afterSuccess) => {
    if (mutationBusy || uncertainMutation) return;
    setMutationBusy(true); setPageError('');
    let result;
    try {
      result = await request(payload);
    } catch (error) {
      if (isAmbiguous(error)) {
        setUncertainMutation({ label, payload, request, afterSuccess });
        setConfirm(null);
        setForm(null);
        if (label === 'Account deletion') setDeletionTarget(null);
        setPageError(`${label} may have completed, but the response could not be confirmed. Do not create a new request.`);
      } else {
        setPageError(error.message || `${label} failed.`);
      }
      setMutationBusy(false);
      return null;
    }
    setConfirm(null);
    setUncertainMutation(null);
    toast({ title: 'Change confirmed', description: `${label} completed successfully.` });
    try { await afterSuccess?.(result); }
    catch { setPageError(`${label} succeeded, but refreshed details could not be loaded. Refresh the view to reconcile.`); }
    finally { setMutationBusy(false); }
    return result;
  };

  const retryUncertain = async () => {
    if (!uncertainMutation || mutationBusy) return;
    const pending = uncertainMutation;
    setMutationBusy(true);
    let result;
    try {
      result = await pending.request(pending.payload);
    } catch (error) {
      if (!isAmbiguous(error)) { setUncertainMutation(null); setPageError(error.message || `${pending.label} failed.`); }
      else setPageError(`${pending.label} is still unconfirmed. The original request key is retained; do not submit a new operation.`);
      setMutationBusy(false);
      return;
    }
    setUncertainMutation(null); setConfirm(null); setPageError('');
    toast({ title: 'Change confirmed', description: `${pending.label} completed successfully.` });
    try { await pending.afterSuccess?.(result); }
    catch { setPageError(`${pending.label} succeeded, but refreshed details could not be loaded. Refresh the view to reconcile.`); }
    finally { setMutationBusy(false); }
  };

  const openUser = (id) => { setHistoryPage(1); setAdjustment({ operation: 'add', amount: '', reason: '' }); setGrantForm({ chapter_id: '', reason: '' }); setAccessReason(''); setSelectedUserId(id); setUserTab('account'); setSection('users'); };
  const refreshSelectedUser = async () => { if (selectedUserId) await refreshUserRecords(selectedUserId); };
  const submitAccountDeletion = async (payload) => {
    if (!deletionTarget || mutationBusy || uncertainMutation) return;
    const target = deletionTarget;
    const nextPage = directory.items?.length === 1 && directoryPage > 1 ? directoryPage - 1 : directoryPage;
    await runMutation('Account deletion', payload,
      (body) => developerAPI.deleteUser(target.id, body),
      async () => {
        setDeletionTarget(null);
        setSelectedUserId((current) => current === target.id ? null : current);
        setDirectoryPage(nextPage);
        const response = await developerAPI.listUsers({
          limit: PAGE_SIZE, skip: (nextPage - 1) * PAGE_SIZE,
          search: search.trim() || undefined,
          is_active: statusFilter === '' ? undefined : statusFilter === 'active',
          sort_by: sortBy, sort_order: sortBy === 'username' ? 'asc' : 'desc',
        });
        setDirectory(response);
      },
    );
  };
  const submitLevelAdjustment = async (payload) => {
    if (!levelTarget || mutationBusy || uncertainMutation) return;
    const target = levelTarget;
    await runMutation('Level adjustment', payload,
      (body) => developerAPI.adjustUserLevel(target.id, body),
      async () => {
        setLevelTarget(null);
        await refreshUserRecords(target.id);
        if (target.id === user?.id) await onRefreshProfile?.();
      },
    );
  };

  const submitNewUser = async (payload) => {
    if (!createUserOpen || mutationBusy || uncertainMutation) return;
    await runMutation('User creation', payload,
      (body) => developerAPI.createUser(body),
      async (created) => {
        setCreateUserOpen(false);
        setDirectoryPage(1);
        setSearch('');
        setStatusFilter('');
        setSortBy('created_at');
        const response = await developerAPI.listUsers({ limit: PAGE_SIZE, skip: 0, sort_by: 'created_at', sort_order: 'desc' });
        setDirectory(response);
        setSection('users');
        setSelectedUserId(null);
        if (created?.email_verified !== false) setPageError('Account created, but email verification status could not be confirmed.');
      },
    );
  };

  if (authState === 'checking') return <div className="flex min-h-screen items-center justify-center bg-slate-950 text-emerald-200"><LoaderCircle className="mr-3 h-5 w-5 animate-spin" />Verifying developer access…</div>;
  if (!authorized) return <main className="flex min-h-screen items-center justify-center bg-slate-950 px-4 text-white"><Card className="max-w-lg text-center"><ShieldCheck className="mx-auto h-10 w-10 text-amber-300" /><h1 className="mt-4 text-2xl font-bold">{authState === 'denied' ? 'Developer access denied' : 'Developer tools unavailable'}</h1><p className="mt-2 text-slate-400">{authState === 'denied' ? 'This account is not authorized for the private developer dashboard.' : 'The backend could not verify developer access. No developer privileges have been assumed.'}</p><button className={`${buttonClass} mt-6`} onClick={onReturnToStudent}>Return to Cramspace</button></Card></main>;

  const navTo = (id) => { setSection(id); setSelectedUserId(null); setPageError(''); };
  const dashboardTitle = selectedUserId ? userDetail?.account?.username || 'User inspection' : NAV.find(([id]) => id === section)?.[1] || 'Developer tools';

  return <div className="min-h-screen bg-[#07110e] text-slate-100">
    <div className="border-b border-emerald-950 bg-gradient-to-r from-green-950 via-slate-950 to-black px-4 py-3 sm:px-6">
      <div className="mx-auto flex max-w-[1600px] items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3"><div className="rounded-xl bg-emerald-500/15 p-2 text-emerald-300"><ShieldCheck className="h-5 w-5" /></div><div><p className="text-xs font-bold tracking-[0.18em] text-emerald-400">CRAMSPACE</p><p className="text-sm font-semibold text-white">Private developer tools</p></div><StatusPill positive>Backend verified</StatusPill></div>
        <div className="flex shrink-0 gap-2"><button className={secondaryClass} onClick={onReturnToStudent}><ArrowLeft className="h-4 w-4" /><span className="hidden sm:inline">Student app</span></button><button className={secondaryClass} onClick={onLogout}><LogOut className="h-4 w-4" /><span className="hidden sm:inline">Log out</span></button></div>
      </div>
    </div>
    <div className="mx-auto flex max-w-[1600px] flex-col gap-5 px-3 py-5 sm:px-6 lg:flex-row lg:py-8">
      <aside className="w-full shrink-0 lg:w-60">
        <Card className="p-3 lg:sticky lg:top-5">
          <p className="px-3 pb-2 pt-1 text-xs font-bold uppercase tracking-widest text-slate-500">Workspace</p>
          <nav className="flex gap-1 overflow-x-auto lg:flex-col" aria-label="Developer dashboard sections">
            {NAV.map(([id, label, Icon]) => { const iconNode = React.createElement(Icon, { className: 'h-4 w-4' }); return <button key={id} onClick={() => navTo(id)} className={`flex shrink-0 items-center gap-3 rounded-lg px-3 py-2.5 text-left text-sm font-medium transition ${section === id && !selectedUserId ? 'bg-emerald-500/15 text-emerald-200 ring-1 ring-emerald-700/40' : 'text-slate-400 hover:bg-white/5 hover:text-white'}`}>{iconNode}{label}</button>; })}
          </nav>
          <div className="mt-4 hidden rounded-xl border border-slate-800 bg-slate-900/70 p-3 text-xs text-slate-500 lg:block"><p className="font-semibold text-slate-300">Signed in as</p><p className="mt-1 truncate">{user?.inGameName || 'Developer'}</p><p className="mt-2">Authorization is checked by the backend for each protected request.</p></div>
        </Card>
      </aside>
      <main className="min-w-0 flex-1">
        <div className="mb-4 flex items-center justify-between"><p className="text-sm text-slate-500">Developer workspace <span className="px-1">/</span><span className="text-slate-300">{dashboardTitle}</span></p><button className={secondaryClass} onClick={() => selectedUserId ? refreshSelectedUser() : setSection((s) => { setPageError(''); return s; })}><RefreshCw className="h-4 w-4" /><span className="hidden sm:inline">Refresh</span></button></div>
        <MutationNotice uncertain={uncertainMutation} onRetry={retryUncertain} busy={mutationBusy} />
        {pageError && <div className="mb-5 flex items-start gap-2 rounded-xl border border-rose-800/70 bg-rose-950/30 p-4 text-sm text-rose-200"><CircleAlert className="mt-0.5 h-4 w-4 shrink-0" /><span>{pageError}</span></div>}
        {section === 'overview' && !selectedUserId && <OverviewPage overview={overview} loading={loading} onOpen={openUser} onNavigate={navTo} />}
        {section === 'users' && !selectedUserId && <UsersPage directory={directory} loading={loading} page={directoryPage} setPage={setDirectoryPage} search={search} setSearch={(v) => { setDirectoryPage(1); setSearch(v); }} statusFilter={statusFilter} setStatusFilter={(v) => { setDirectoryPage(1); setStatusFilter(v); }} sortBy={sortBy} setSortBy={setSortBy} onOpen={openUser} onCreate={() => setCreateUserOpen(true)} onDelete={setDeletionTarget} onLevelAdjust={setLevelTarget} />}
        {section === 'users' && selectedUserId && <UserDetailPage detail={userDetail} quiz={userQuiz} coins={userCoins} adjustmentHistory={adjustmentHistory} accessHistory={userAccessHistory} loading={loading} tab={userTab} setTab={setUserTab} onBack={() => { setSelectedUserId(null); }} onDelete={setDeletionTarget} onLevelAdjust={setLevelTarget} page={historyPage} setPage={setHistoryPage} chapters={chapters.items} adjustment={adjustment} setAdjustment={setAdjustment} grantForm={grantForm} setGrantForm={setGrantForm} accessReason={accessReason} setAccessReason={setAccessReason} onReviewAdjustment={() => {
          if (!userDetail || uncertainMutation) return;
          const validationError = validateCramcoinAdjustment(adjustment.operation, adjustment.amount, adjustment.reason);
          if (validationError) { setPageError(validationError); return; }
          const amount = Number(adjustment.amount);
          try { setConfirm({ kind: 'adjust', payload: { operation: adjustment.operation, amount, reason: adjustment.reason.trim(), idempotency_key: newKey() } }); } catch (error) { setPageError(error.message); }
        }} onGrant={(chapterId) => {
          if (!grantForm.reason.trim() || grantForm.reason.trim().length < 10) { setPageError('Grant reason must contain at least 10 characters.'); return; }
          try { setConfirm({ kind: 'grant', chapterId, payload: { chapter_id: chapterId, reason: grantForm.reason.trim(), idempotency_key: newKey() } }); } catch (error) { setPageError(error.message); }
        }} onRevoke={(chapterId) => {
          if (!accessReason.trim() || accessReason.trim().length < 10) { setPageError('Revocation reason must contain at least 10 characters.'); return; }
          try { setConfirm({ kind: 'revoke', chapterId, payload: { chapter_id: chapterId, reason: accessReason.trim(), idempotency_key: newKey() } }); } catch (error) { setPageError(error.message); }
        }} mutationBusy={mutationBusy} blocked={Boolean(uncertainMutation)} />}
        {section === 'subjects' && !selectedUserId && <SubjectsPage data={subjects} loading={loading} page={subjectPage} setPage={setSubjectPage} setForm={(value) => setForm({ ...value, values: value.mode === 'create' ? { is_active: true } : value.values })} setPageError={setPageError} />}
        {section === 'chapters' && !selectedUserId && <ChaptersPage data={chapters} subjects={subjects.items} loading={loading} page={chapterPage} setPage={setChapterPage} setForm={(value) => setForm({ ...value, values: value.mode === 'create' ? { difficulty: 'Easy', order_index: 0, is_active: true, is_locked: false, unlock_cost: 0 } : value.values, subjects: subjects.items })} setPageError={setPageError} />}
        {section === 'questions' && !selectedUserId && <QuestionsPage data={questions} subjects={subjects.items} chapters={chapters.items} loading={loading} page={questionSearchPage} setPage={setQuestionSearchPage} filters={questionFilters} setFilters={setQuestionFilters} onReload={loadQuestions} busy={mutationBusy || Boolean(uncertainMutation)} onMutate={(title, payload, request, done) => runMutation(title, payload, request, done)} selectedQuestion={selectedQuestion} setSelectedQuestion={setSelectedQuestion} setForm={(value) => setForm({ ...value, chapters: chapters.items })} versions={questionVersions} setVersions={setQuestionVersions} setPageError={setPageError} />}
        {section === 'audit' && !selectedUserId && <AuditUnavailable onUsers={() => navTo('users')} />}
      </main>
    </div>
    {confirm && <ConfirmDialog title={confirm.kind === 'adjust' ? 'Confirm Cramcoin adjustment' : confirm.kind === 'grant' ? 'Confirm chapter access grant' : confirm.kind === 'revoke' ? 'Confirm developer grant revocation' : `Confirm ${confirm.title}`} busy={mutationBusy} onCancel={() => !mutationBusy && setConfirm(null)} confirmText="Apply change" onConfirm={async () => {
      const id = selectedUserId;
      if (confirm.kind === 'adjust') await runMutation('Cramcoin adjustment', confirm.payload, (payload) => developerAPI.adjustCramcoins(id, payload), async () => { await refreshUserRecords(id); if (id === user?.id) await onRefreshProfile?.(); });
      else if (confirm.kind === 'grant') await runMutation('Chapter grant', confirm.payload, (payload) => developerAPI.grantChapter(id, payload), async () => { setGrantForm((current) => ({ ...current, reason: '' })); await refreshUserRecords(id); if (id === user?.id) await onRefreshProfile?.(); });
      else if (confirm.kind === 'revoke') await runMutation('Chapter grant revocation', confirm.payload, (payload) => developerAPI.revokeChapter(id, confirm.chapterId, payload), async () => { setAccessReason(''); await refreshUserRecords(id); if (id === user?.id) await onRefreshProfile?.(); });
    }}>
        {confirm.kind === 'adjust' ? <><p>{confirm.payload.operation === 'add' ? 'Add' : confirm.payload.operation === 'deduct' ? 'Deduct' : 'Set the balance to'} <strong>{confirm.payload.amount.toLocaleString()} Cramcoins</strong> for <strong>{userDetail?.account?.username}</strong>?</p><p className="mt-2">Reason: {confirm.payload.reason}</p></>
        : confirm.kind === 'grant' ? <p>Grant individual access to this chapter without charging coins? This does not change global chapter availability.</p>
          : confirm.kind === 'revoke' ? <p>Remove this developer-granted entitlement? No refund will be issued and historical quiz attempts will remain.</p>
            : confirm.description}
      <p className="mt-3 break-all font-mono text-xs text-slate-500">Idempotency key: {confirm.payload?.idempotency_key}</p>
    </ConfirmDialog>}
    {form && <ContentFormModal form={form} onClose={() => setForm(null)} onSubmit={async (payload, request, label) => {
      await runMutation(label, payload, request, async () => { setForm(null); await Promise.all([loadSubjects(), loadChapters(), loadQuestions()]); });
    }} busy={mutationBusy} blocked={Boolean(uncertainMutation)} setPageError={setPageError} />}
    {deletionTarget && <DeleteAccountDialog account={deletionTarget} busy={mutationBusy} blocked={Boolean(uncertainMutation)} onCancel={() => !mutationBusy && setDeletionTarget(null)} onConfirm={(payload) => submitAccountDeletion(payload)} setPageError={setPageError} />}
    {levelTarget && <LevelAdjustmentDialog account={levelTarget} busy={mutationBusy} blocked={Boolean(uncertainMutation)} onCancel={() => !mutationBusy && setLevelTarget(null)} onConfirm={submitLevelAdjustment} setPageError={setPageError} />}
    {createUserOpen && <CreateUserDialog busy={mutationBusy} blocked={Boolean(uncertainMutation)} onCancel={() => !mutationBusy && !uncertainMutation && setCreateUserOpen(false)} onConfirm={submitNewUser} setPageError={setPageError} />}
  </div>;
}

function OverviewPage({ overview, loading, onOpen, onNavigate }) {
  return <><SectionTitle eyebrow="Workspace" title="Developer overview" description="A read-only snapshot of current accounts and content, provided by the protected backend APIs." />
    {loading && !overview ? <Card>Loading overview…</Card> : overview ? <>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <StatCard icon={Users} label="Registered accounts" value={overview.users.total ?? 'Unavailable'} />
        <StatCard icon={BookOpen} label="Subjects" value={overview.subjectData.total ?? 'Unavailable'} />
        <StatCard icon={BookOpen} label="Chapters" value={overview.chapterData.total ?? 'Unavailable'} />
      </div>
      <Card className="mt-5"><div className="mb-4 flex items-center justify-between"><div><h2 className="text-lg font-semibold">Recently registered</h2><p className="text-sm text-slate-500">Newest accounts returned by the user directory.</p></div><button className={secondaryClass} onClick={() => onNavigate('users')}>Open directory</button></div>
        <DataTable headers={['Username', 'Status', 'Cramcoins', 'Level', 'Registered', '']} loading={false} empty="No registered users yet.">
          {overview.users.items.map((item) => <tr key={item.id} className="border-b border-slate-900"><td className="px-3 py-3 font-semibold text-white">{item.username}</td><td className="px-3 py-3"><StatusPill positive={item.is_active}>{item.is_active ? 'Active' : 'Inactive'}</StatusPill></td><td className="px-3 py-3">{valueText(item.cramcoins)}</td><td className="px-3 py-3">{valueText(item.level)}</td><td className="px-3 py-3 text-slate-400">{dateText(item.created_at)}</td><td className="px-3 py-3"><button className="text-emerald-300 hover:text-emerald-200" onClick={() => onOpen(item.id)}>Inspect</button></td></tr>)}
        </DataTable>
      </Card>
      <div className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">{[['users', 'Inspect users', 'Review profiles, history and controlled testing tools.'], ['subjects', 'Manage subjects', 'Edit supported subject metadata.'], ['chapters', 'Manage chapters', 'Control chapter metadata and global access settings.'], ['questions', 'Manage questions', 'Create versioned question-bank changes.'], ['audit', 'Audit history', 'Review available per-user audit records.']].map(([id, title, desc]) => <button key={id} onClick={() => onNavigate(id)} className="rounded-2xl border border-slate-800 bg-slate-950/50 p-4 text-left transition hover:border-emerald-800 hover:bg-emerald-950/20"><h3 className="font-semibold text-white">{title}</h3><p className="mt-1 text-sm text-slate-500">{desc}</p></button>)}</div>
    </> : <Card>Overview data is unavailable.</Card>}
  </>;
}

function StatCard({ icon: Icon, label, value }) {
  const iconNode = React.createElement(Icon, { className: 'h-5 w-5' });
  return <Card className="flex items-center gap-4"><div className="rounded-xl bg-emerald-500/10 p-3 text-emerald-300">{iconNode}</div><div><p className="text-sm text-slate-500">{label}</p><p className="mt-1 text-2xl font-bold text-white">{value}</p></div></Card>;
}

function UsersPage({ directory, loading, page, setPage, search, setSearch, statusFilter, setStatusFilter, sortBy, setSortBy, onOpen, onCreate, onDelete, onLevelAdjust }) {
  return <><SectionTitle eyebrow="Accounts" title="User directory" description="Search and inspect registered student accounts. Authentication data is excluded." actions={<button className={buttonClass} disabled={loading} onClick={onCreate}><Plus className="h-4 w-4" />Add New User</button>} />
    <Card><div className="mb-5 grid gap-3 md:grid-cols-[1fr_180px_200px]"><Field label="Search username, email, or ID"><div className="relative"><Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-500" /><input className={`${inputClass} pl-9`} value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search accounts" /></div></Field><Field label="Account status"><select className={inputClass} value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}><option value="">All accounts</option><option value="active">Active</option><option value="inactive">Inactive</option></select></Field><Field label="Sort by"><select className={inputClass} value={sortBy} onChange={(event) => setSortBy(event.target.value)}><option value="created_at">Registration date</option><option value="username">Username</option><option value="cramcoins">Cramcoin balance</option></select></Field></div>
      <DataTable headers={['Username', 'User ID', 'Email', 'Email verification', 'Status', 'Cramcoins', 'Level', 'Completed quizzes', 'Actions']} loading={loading} empty="No users match these filters.">
        {directory.items?.map((item) => <tr key={item.id} className="border-b border-slate-900"><td className="px-3 py-3 font-semibold text-white">{item.username || 'Unavailable'}</td><td className="max-w-36 truncate px-3 py-3 font-mono text-xs text-slate-500" title={item.id}>{item.id}</td><td className="px-3 py-3 text-slate-300">{item.email || 'Unavailable'}</td><td className="px-3 py-3"><StatusPill positive={item.email_verified === true}>{item.email_verified === true ? 'Verified' : 'Unverified'}</StatusPill></td><td className="px-3 py-3"><StatusPill positive={item.is_active}>{item.is_active ? 'Active' : 'Inactive'}</StatusPill></td><td className="px-3 py-3">{valueText(item.cramcoins)}</td><td className="px-3 py-3">{valueText(item.level)}</td><td className="px-3 py-3">{valueText(item.total_completed_quizzes)}</td><td className="px-3 py-3"><div className="flex items-center gap-3"><button className="font-semibold text-emerald-300 hover:text-emerald-200" onClick={() => onOpen(item.id)}>Inspect</button>{item.deletion_protected === false && <><button className="font-semibold text-amber-300 hover:text-amber-200" onClick={() => onLevelAdjust({ id: item.id, username: item.username, level: item.level })}>Change level</button><button className="inline-flex items-center gap-1 font-semibold text-rose-300 hover:text-rose-200" onClick={() => onDelete(item)}><Trash2 className="h-4 w-4" />Delete</button></>}</div></td></tr>)}
      </DataTable>
      <Pager page={page} total={directory.total || 0} limit={PAGE_SIZE} onPage={setPage} />
    </Card>
  </>;
}

const USER_TABS = [['account', 'Account'], ['progress', 'Progress'], ['coins', 'Cramcoins'], ['access', 'Chapter access'], ['quests', 'Quests & achievements'], ['quizzes', 'Quiz activity'], ['coin-history', 'Cramcoin history'], ['access-history', 'Access history']];

function UserDetailPage({ detail, quiz, coins, adjustmentHistory, accessHistory, loading, tab, setTab, onBack, onDelete, onLevelAdjust, page, setPage, chapters, adjustment, setAdjustment, grantForm, setGrantForm, accessReason, setAccessReason, onReviewAdjustment, onGrant, onRevoke, mutationBusy, blocked }) {
  if (!detail && loading) return <Card>Loading user inspection…</Card>;
  if (!detail) return <Card><p>User information is unavailable.</p><button className={`${secondaryClass} mt-4`} onClick={onBack}>Back to directory</button></Card>;
  const { account = {}, cramcoins = {}, learning_activity: activity = {}, chapter_access: access = {}, quests = {}, achievements = [] } = detail;
  const entitlementIds = new Set([...(access.purchased || []), ...(access.developer_granted || []), ...(access.legacy_unknown || [])].map((item) => item.chapter_id));
  return <>
    <SectionTitle eyebrow="User inspection" title={account.username || 'Account'} description={`Account ID: ${account.id} · Current level: ${cramcoins.level_stored || 'Novice'}`} actions={<div className="flex flex-wrap gap-2"><button className={secondaryClass} onClick={onBack}><ArrowLeft className="h-4 w-4" />Back to users</button>{account.deletion_protected === false && <><button className="inline-flex items-center justify-center gap-2 rounded-lg border border-amber-800 px-4 py-2 text-sm font-semibold text-amber-200 hover:bg-amber-950/50" onClick={() => onLevelAdjust({ id: account.id, username: account.username, level: cramcoins.level_stored || 'Novice' })}>Change level</button><button className="inline-flex items-center justify-center gap-2 rounded-lg border border-rose-800 px-4 py-2 text-sm font-semibold text-rose-200 hover:bg-rose-950/50" onClick={() => onDelete({ id: account.id, username: account.username })}><Trash2 className="h-4 w-4" />Delete account</button></>}</div>} />
    <div className="mb-5 flex gap-2 overflow-x-auto border-b border-slate-800 pb-2">{USER_TABS.map(([id, label]) => <button key={id} onClick={() => { setTab(id); setPage(1); }} className={`shrink-0 rounded-lg px-3 py-2 text-sm ${tab === id ? 'bg-emerald-500/15 font-semibold text-emerald-200' : 'text-slate-400 hover:bg-white/5 hover:text-white'}`}>{label}</button>)}</div>
    {tab === 'account' && <div className="grid gap-4 md:grid-cols-2"><Card><h2 className="mb-4 text-lg font-semibold">Account information</h2><InfoGrid rows={[
      ['Username', account.username], ['User ID', account.id], ['Email', account.email], ['Email verification', account.email_verified === true ? 'Verified' : 'Unverified'], ['Status', account.is_active === undefined ? null : account.is_active ? 'Active' : 'Inactive'], ['Registered', dateText(account.created_at)], ['Last activity', dateText(account.last_active)], ['Last login', dateText(account.last_login)],
    ]} /></Card><Card><h2 className="mb-4 text-lg font-semibold">At a glance</h2><div className="grid grid-cols-2 gap-3"><MiniStat label="Cramcoins" value={cramcoins.balance} /><MiniStat label="Current level" value={cramcoins.level_stored} /><MiniStat label="Completed quizzes" value={activity.total_completed_quizzes?.value} /><MiniStat label="Questions answered" value={activity.profile_aggregates?.total_questions} /></div></Card></div>}
    {tab === 'progress' && <div className="grid gap-4 md:grid-cols-2"><Card><h2 className="mb-4 text-lg font-semibold">Profile aggregates</h2><InfoGrid rows={Object.entries(activity.profile_aggregates || {}).map(([key, value]) => [humanize(key), value])} /></Card><Card><h2 className="mb-4 text-lg font-semibold">Stored user statistics</h2>{activity.stored_user_stats?.available ? <InfoGrid rows={Object.entries(activity.stored_user_stats).filter(([key]) => key !== 'available').map(([key, value]) => [humanize(key), typeof value === 'object' ? JSON.stringify(value) : value])} /> : <Unavailable reason={activity.stored_user_stats?.reason} />}</Card><Card className="md:col-span-2"><h2 className="mb-3 text-lg font-semibold">Level progression</h2><InfoGrid rows={ [['Current level', cramcoins.level_stored], ['Progression points earned', cramcoins.level_progression_points], ['Current baseline', cramcoins.level_baseline], ['Baseline point total', cramcoins.level_baseline_points], ['Experience', cramcoins.experience?.available ? cramcoins.experience.value : 'Unavailable']] } />{cramcoins.experience?.reason && <p className="mt-3 text-sm text-slate-500">{cramcoins.experience.reason}</p>}</Card></div>}
    {tab === 'coins' && <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(320px,0.8fr)]"><Card><h2 className="text-lg font-semibold">Current Cramcoin balance</h2><p className="mt-2 text-4xl font-bold text-emerald-300">{valueText(cramcoins.balance)}</p><p className="mt-2 text-sm text-slate-500">Current level: {valueText(cramcoins.level_stored)} · Gameplay progression points: {valueText(cramcoins.level_progression_points)}</p><div className="mt-4 rounded-xl border border-slate-800 bg-slate-900/50 p-3 text-sm text-slate-400">Reward lifetime totals are not maintained consistently across all reward sources: {cramcoins.reward_totals_by_source?.reason || 'unavailable'}.</div></Card>
      <Card><h2 className="mb-4 text-lg font-semibold">Adjust balance</h2><div className="space-y-4"><Field label="Operation"><select className={inputClass} value={adjustment.operation} onChange={(event) => setAdjustment({ ...adjustment, operation: event.target.value })}><option value="add">Add Cramcoins</option><option value="deduct">Deduct Cramcoins</option><option value="set">Set balance</option></select></Field><Field label={adjustment.operation === 'set' ? 'New balance' : 'Amount'}><input className={inputClass} type="number" min={adjustment.operation === 'set' ? '0' : '1'} max={MAX_CRAMCOIN_ADJUSTMENT} step="1" value={adjustment.amount} onChange={(event) => setAdjustment({ ...adjustment, amount: event.target.value })} /></Field><Field label="Reason (at least 10 characters, required)"><textarea className={inputClass} rows="3" minLength="10" maxLength="500" value={adjustment.reason} onChange={(event) => setAdjustment({ ...adjustment, reason: event.target.value })} placeholder="Explain why this adjustment is needed" /></Field><button className={buttonClass} disabled={mutationBusy || blocked} onClick={onReviewAdjustment}>Review adjustment</button></div></Card>
      <Card className="xl:col-span-2"><div className="mb-3 flex items-center justify-between"><div><h2 className="text-lg font-semibold">Adjustment ledger</h2><p className="text-sm text-slate-500">Audited developer adjustments only.</p></div></div>{adjustmentHistory.error && <Unavailable reason={adjustmentHistory.error} />}<DataTable headers={['Operation', 'Requested', 'Balance change', 'Previous → new', 'Reason', 'Developer', 'Request key', 'Date']} loading={loading} empty="No developer adjustments recorded.">{adjustmentHistory.items?.map((record) => <tr key={record.adjustment_id} className="border-b border-slate-900"><td className="px-3 py-3">{record.operation}</td><td className="px-3 py-3">{record.requested_amount}</td><td className="px-3 py-3">{record.actual_change > 0 ? '+' : ''}{record.actual_change}</td><td className="px-3 py-3">{record.previous_balance} → {record.new_balance}</td><td className="max-w-56 px-3 py-3 text-slate-400">{record.reason}</td><td className="max-w-36 break-all px-3 py-3 font-mono text-xs text-slate-500">{record.developer_user_id}</td><td className="max-w-36 break-all px-3 py-3 font-mono text-xs text-slate-500">{record.idempotency_key}</td><td className="px-3 py-3 text-slate-400">{dateText(record.created_at)}</td></tr>)}</DataTable><p className="mt-2 text-xs text-slate-500">The source-labelled partial reward view is available under Cramcoin history.</p></Card></div>}
      {tab === 'coins' && adjustmentHistory.items?.length > 0 && <div className="flex items-center justify-between text-sm text-slate-500"><span>Adjustment history page {page}</span><div className="flex gap-2"><button className={secondaryClass} disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button><button className={secondaryClass} disabled={adjustmentHistory.items.length < PAGE_SIZE} onClick={() => setPage(page + 1)}>Next</button></div></div>}
    {tab === 'access' && <div className="space-y-4"><div className="grid gap-4 lg:grid-cols-3"><AccessGroup title="Purchased" items={access.purchased} kind="purchase" /><AccessGroup title="Developer granted" items={access.developer_granted} kind="developer_grant" onRevoke={onRevoke} blocked={blocked} mutationBusy={mutationBusy} /><AccessGroup title="Legacy · provenance unknown" items={access.legacy_unknown} kind="unknown" /></div>
      <Card><h2 className="mb-2 text-lg font-semibold">Revocation reason</h2><p className="mb-3 text-sm text-slate-500">Required when revoking a developer grant. Purchases and unknown legacy access are protected.</p><input className={inputClass} value={accessReason} onChange={(event) => setAccessReason(event.target.value)} maxLength="500" placeholder="Enter a reason (at least 10 characters)" /></Card>
      <Card><h2 className="mb-3 text-lg font-semibold">Grant individual access</h2><p className="mb-4 text-sm text-slate-500">This grants only this user’s entitlement. It does not change chapter availability or charge Cramcoins.</p><div className="grid gap-3 md:grid-cols-[1fr_1fr_auto] md:items-end"><Field label="Chapter"><select className={inputClass} value={grantForm.chapter_id} onChange={(event) => setGrantForm({ ...grantForm, chapter_id: event.target.value })}><option value="">Choose chapter</option>{chapters.filter((chapter) => !entitlementIds.has(chapter.id)).map((chapter) => <option key={chapter.id} value={chapter.id}>{chapter.name} · {chapter.subject_id}</option>)}</select></Field><Field label="Reason (10+ characters)"><input className={inputClass} maxLength="500" value={grantForm.reason} onChange={(event) => setGrantForm({ ...grantForm, reason: event.target.value })} /></Field><button className={buttonClass} disabled={!grantForm.chapter_id || mutationBusy || blocked} onClick={() => onGrant(grantForm.chapter_id)}><Plus className="h-4 w-4" />Grant</button></div></Card>
      <Card><h2 className="mb-4 text-lg font-semibold">Effective access by chapter</h2><DataTable headers={['Chapter', 'Active', 'Global setting', 'Individual provenance', 'Effective access']} empty="No chapters are available in the current page.">{chapters.map((chapter) => {
        const provenance = (access.purchased || []).some((entry) => entry.chapter_id === chapter.id) ? 'Purchased'
          : (access.developer_granted || []).some((entry) => entry.chapter_id === chapter.id) ? 'Developer grant'
            : (access.legacy_unknown || []).some((entry) => entry.chapter_id === chapter.id) ? 'Legacy · unknown'
              : 'None';
        const accessible = chapter.is_active !== false && (!chapter.is_locked || provenance !== 'None');
        return <tr key={chapter.id} className="border-b border-slate-900"><td className="px-3 py-3">{chapter.name}</td><td className="px-3 py-3">{chapter.is_active === false ? 'Inactive' : 'Active'}</td><td className="px-3 py-3">{chapter.is_locked ? `Locked · ${chapter.unlock_cost} coins` : 'Globally free'}</td><td className="px-3 py-3">{provenance}</td><td className="px-3 py-3"><StatusPill positive={accessible}>{accessible ? 'Accessible' : 'Requires purchase'}</StatusPill></td></tr>;
      })}</DataTable><p className="mt-3 text-xs text-slate-600">Only the first 200 chapters are loaded for this view. Global rules and explicit entitlements are shown separately.</p></Card>
    </div>}
    {tab === 'quests' && <div className="grid gap-4 lg:grid-cols-2"><Card><h2 className="mb-4 text-lg font-semibold">Current UTC daily quests</h2>{quests.current_utc_day?.available ? <><p className="mb-3 text-sm text-slate-400">{quests.current_utc_day.date} · {quests.current_utc_day.completed_count} completed · {quests.current_utc_day.unclaimed_completed_quest_count} completed rewards unclaimed</p><div className="space-y-3">{quests.current_utc_day.quests.map((quest) => <div key={quest.id} className="rounded-xl border border-slate-800 p-3"><div className="flex justify-between gap-3"><p className="font-medium">{quest.title}</p><StatusPill positive={quest.is_completed}>{quest.is_claimed ? 'Claimed' : quest.is_completed ? 'Completed' : 'In progress'}</StatusPill></div><p className="mt-1 text-sm text-slate-500">{quest.current_progress}/{quest.target_value} · Reward {valueText(quest.reward_coins)} Cramcoins</p></div>)}</div><p className="mt-4 text-xs text-slate-500">Milestone eligible: {quests.current_utc_day.milestone_eligible ? 'Yes' : 'No'} · Claimed: {quests.current_utc_day.milestone_claimed ? 'Yes' : 'No'}</p></> : <Unavailable reason={quests.current_utc_day?.reason} />}</Card><Card><h2 className="mb-4 text-lg font-semibold">Achievements</h2>{achievements.length ? <div className="space-y-3">{achievements.map((achievement) => <div key={achievement.id} className="rounded-xl border border-slate-800 p-3"><div className="flex justify-between"><p className="font-medium">{achievement.name}</p><StatusPill positive={achievement.unlocked}>{achievement.unlocked ? 'Unlocked' : 'Locked'}</StatusPill></div><p className="mt-1 text-sm text-slate-500">{achievement.description}</p>{achievement.unlock_date && <p className="mt-1 text-xs text-slate-600">{dateText(achievement.unlock_date)}</p>}</div>)}</div> : <p className="text-sm text-slate-500">No achievement records.</p>}</Card><Card className="lg:col-span-2"><h2 className="mb-4 text-lg font-semibold">Recent quest reward ledger records</h2><DataTable headers={['Type', 'Date', 'Quest', 'Amount', 'Balance effect', 'Claim recorded']} loading={loading} empty="No quest ledger entries returned.">{quests.recent_reward_ledger_records?.map((record, index) => <tr key={`${record.date}-${record.quest_id}-${index}`} className="border-b border-slate-900"><td className="px-3 py-3">{record.event_type}</td><td className="px-3 py-3">{record.date || 'Unavailable'}</td><td className="px-3 py-3">{record.quest_id || 'Daily milestone'}</td><td className="px-3 py-3">{valueText(record.amount)}</td><td className="px-3 py-3">{record.balance_effect_confirmed ? 'Confirmed' : 'Unconfirmed'}</td><td className="px-3 py-3">{record.claim_recorded ? 'Yes' : 'No'}</td></tr>)}</DataTable></Card></div>}
    {tab === 'quizzes' && <QuizHistoryTable quiz={quiz} loading={loading} page={page} setPage={setPage} />}
    {tab === 'coin-history' && <CoinHistoryTable coins={coins} loading={loading} page={page} setPage={setPage} />}
    {tab === 'access-history' && <AccessHistoryTable history={accessHistory} loading={loading} page={page} setPage={setPage} accessReason={accessReason} setAccessReason={setAccessReason} onRevoke={onRevoke} busy={mutationBusy || blocked} />}
  </>;
}

function InfoGrid({ rows }) {
  return <dl className="grid gap-x-5 gap-y-3 sm:grid-cols-2">{rows.map(([label, value]) => <div key={label} className="min-w-0"><dt className="text-xs uppercase tracking-wide text-slate-500">{label}</dt><dd className="mt-1 break-words text-sm text-slate-200">{valueText(value)}</dd></div>)}</dl>;
}
function MiniStat({ label, value }) { return <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3"><p className="text-xs text-slate-500">{label}</p><p className="mt-1 font-semibold text-white">{valueText(value)}</p></div>; }
function Unavailable({ reason }) { return <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-sm text-slate-400">{reason || 'This information is not available from the current backend data.'}</div>; }
function humanize(key) { return key.replaceAll('_', ' ').replace(/\b\w/g, (char) => char.toUpperCase()); }

function AccessGroup({ title, items = [], kind, onRevoke, blocked, mutationBusy }) {
  return <Card><h2 className="mb-3 text-lg font-semibold">{title} <span className="text-sm text-slate-500">({items.length})</span></h2>{items.length ? <div className="space-y-3">{items.map((item) => <div key={`${kind}-${item.chapter_id}`} className="rounded-xl border border-slate-800 p-3"><div className="flex items-start justify-between gap-2"><div><p className="font-medium text-white">{item.chapter_name || item.chapter_id}</p><p className="mt-1 break-all font-mono text-xs text-slate-600">{item.chapter_id}</p></div>{item.is_active === false && <StatusPill>Inactive chapter</StatusPill>}</div><p className="mt-2 text-xs text-slate-400">Global: {item.is_locked ? `Locked · ${valueText(item.unlock_cost)} coins` : 'Free'} · {kind === 'unknown' ? 'Origin unknown' : `Source: ${kind}`}</p>{kind === 'developer_grant' && <button disabled={blocked || mutationBusy} className="mt-3 text-xs font-semibold text-rose-300 hover:text-rose-200 disabled:opacity-40" onClick={() => onRevoke?.(item.chapter_id)}>Revoke developer grant</button>}</div>)}</div> : <p className="text-sm text-slate-500">No entries.</p>}</Card>;
}

function QuizHistoryTable({ quiz, loading, page, setPage }) {
  const [expanded, setExpanded] = useState(null);
  return <Card><SectionTitle eyebrow="Learning activity" title="Quiz history" description="Snapshot-backed attempts are distinguished from older attempts without start-time snapshots. Stored answer review is shown only when the attempt contains it." /><DataTable headers={['Attempt', 'Chapter', 'Started', 'Completed', 'Status', 'Score', 'Correct / incorrect', 'Snapshot', '']} loading={loading} empty={quiz.error || 'No quiz attempts recorded.'}>{quiz.items?.map((item) => <React.Fragment key={item.attempt_id}><tr className="border-b border-slate-900"><td className="max-w-36 truncate px-3 py-3 font-mono text-xs" title={item.attempt_id}>{item.attempt_id}</td><td className="px-3 py-3">{item.chapter_name || item.chapter_id || 'Unavailable'}</td><td className="px-3 py-3 text-slate-400">{dateText(item.started_at)}</td><td className="px-3 py-3 text-slate-400">{dateText(item.completed_at)}</td><td className="px-3 py-3"><StatusPill positive={item.status === 'completed'}>{item.status}</StatusPill></td><td className="px-3 py-3">{valueText(item.result?.total_score)}</td><td className="px-3 py-3">{item.result ? `${valueText(item.result.correct_answers)} / ${valueText(item.result.incorrect_answers)}` : 'Unavailable'}</td><td className="px-3 py-3 text-xs">{item.snapshot_status === 'snapshot_based' ? `Snapshot ${item.snapshot_mode || 'available'}` : 'Legacy · not reconstructed'}</td><td className="px-3 py-3">{item.result?.answers?.length > 0 && <button className="text-emerald-300" onClick={() => setExpanded(expanded === item.attempt_id ? null : item.attempt_id)}>{expanded === item.attempt_id ? 'Hide review' : 'Review'}</button>}</td></tr>{expanded === item.attempt_id && <tr><td colSpan="9" className="bg-slate-900/40 p-4"><div className="space-y-3">{item.result.answers.map((answer, index) => <div key={`${answer.question_id}-${index}`} className="rounded-xl border border-slate-800 p-3"><div className="flex flex-wrap justify-between gap-2"><p className="font-medium text-white">{index + 1}. {answer.question || 'Stored question text unavailable'}</p><StatusPill positive={answer.is_correct}>{answer.is_correct ? 'Correct' : answer.selected_answer === null ? 'Unanswered' : 'Incorrect'}</StatusPill></div><p className="mt-2 text-sm text-slate-400">Selected: {answer.selected_answer === null ? 'Unanswered' : answer.options?.[answer.selected_answer] ?? 'Unavailable'} · Correct: {answer.options?.[answer.correct_answer] ?? 'Unavailable'} · Points: {answer.points_earned}/{answer.points_possible}</p>{answer.explanation && <p className="mt-2 text-sm text-slate-500">{answer.explanation}</p>}</div>)}</div></td></tr>}</React.Fragment>)}</DataTable><Pager page={page} total={quiz.total || 0} limit={PAGE_SIZE} onPage={setPage} /></Card>;
}

function CoinHistoryTable({ coins, loading, page, setPage }) {
  return <Card><SectionTitle eyebrow="Economy" title="Cramcoin activity" description="Events with incomplete historical evidence are marked; balances are shown only when the source recorded them." />{coins.history_completeness && <div className="mb-4 rounded-xl border border-amber-700/40 bg-amber-950/20 p-3 text-sm text-amber-100/80">{coins.history_completeness.note}</div>}<DataTable headers={['Event', 'Change', 'Timestamp', 'Source reference', 'Reason', 'Evidence']} loading={loading} empty={coins.error || 'No Cramcoin events available.'}>{coins.items?.map((item, index) => <tr key={`${item.event_type}-${item.event_id || index}`} className="border-b border-slate-900"><td className="px-3 py-3"><p className="font-medium">{humanize(item.event_type || 'unknown')}</p><p className="mt-1 text-xs text-slate-500">{item.previous_balance !== null && item.resulting_balance !== null ? `${item.previous_balance} → ${item.resulting_balance}${item.balance_revision ? ` · rev ${item.balance_revision}` : ''}` : 'Historical balance unavailable'}</p></td><td className={`px-3 py-3 font-semibold ${item.amount_delta > 0 ? 'text-emerald-300' : item.amount_delta < 0 ? 'text-rose-300' : 'text-slate-400'}`}>{item.amount_delta === null || item.amount_delta === undefined ? 'Unavailable' : `${item.amount_delta > 0 ? '+' : ''}${item.amount_delta}`}</td><td className="px-3 py-3 text-slate-400">{dateText(item.occurred_at)}</td><td className="max-w-40 break-all px-3 py-3 font-mono text-xs text-slate-500">{item.source_reference || 'Unavailable'}</td><td className="max-w-48 px-3 py-3 text-slate-400">{item.reason || 'Unavailable'}</td><td className="px-3 py-3"><StatusPill positive={item.balance_effect_confirmed}>{item.balance_effect_confirmed ? 'Ledger confirmed' : 'Incomplete evidence'}</StatusPill><p className="mt-1 max-w-48 text-xs text-slate-600">{item.evidence}</p></td></tr>)}</DataTable><Pager page={page} total={coins.total_returnable_events || 0} limit={PAGE_SIZE} onPage={setPage} /></Card>;
}

function AccessHistoryTable({ history, loading, page, setPage }) {
  return <Card><SectionTitle eyebrow="Entitlements" title="Chapter access history" description="Current purchase entitlements are not purchase-ledger records. Legacy entries retain unknown provenance." />{history.error && <Unavailable reason={history.error} />}<DataTable headers={['Chapter', 'Operation', 'Source', 'Outcome', 'Reason', 'Developer', 'Request key', 'Timestamp']} loading={loading} empty="No chapter-access events or current entitlements.">{history.items?.map((item, index) => <tr key={`${item.record_id || item.chapter_id}-${index}`} className="border-b border-slate-900"><td className="px-3 py-3">{item.chapter_name || item.chapter_id}</td><td className="px-3 py-3">{humanize(item.operation)}</td><td className="px-3 py-3">{item.entitlement_source === 'unknown' ? 'Unknown legacy origin' : item.entitlement_source || 'Unavailable'}</td><td className="px-3 py-3">{item.outcome}</td><td className="px-3 py-3 text-slate-400">{item.reason || (item.record_type === 'current_entitlement_not_purchase_ledger' ? 'Purchase amount/reason not stored' : 'Unavailable')}</td><td className="max-w-36 break-all px-3 py-3 font-mono text-xs text-slate-500">{item.developer_user_id || 'Unavailable'}</td><td className="max-w-36 break-all px-3 py-3 font-mono text-xs text-slate-500">{item.idempotency_key || 'Unavailable'}</td><td className="px-3 py-3 text-slate-400">{dateText(item.created_at)}</td></tr>)}</DataTable><Pager page={page} total={history.total || 0} limit={PAGE_SIZE} onPage={setPage} />
    <p className="mt-4 text-xs text-slate-600">Only developer-granted access can be revoked. Use the Chapter access tab to initiate a revocation.</p>
  </Card>;
}

function AuditUnavailable({ onUsers }) {
  return <><SectionTitle eyebrow="Audit" title="Audit history" description="There is no global audit-feed endpoint in the current backend." /><Card><div className="flex gap-4"><FileClock className="h-7 w-7 shrink-0 text-amber-300" /><div><h2 className="font-semibold text-white">Global audit feed unavailable</h2><p className="mt-2 text-sm text-slate-400">The backend exposes per-user Cramcoin adjustment and chapter-access history, plus question version history. It does not expose a paginated global developer audit endpoint for content operations. This dashboard does not invent or fetch audit data from another source.</p><button className={`${buttonClass} mt-4`} onClick={onUsers}>Open user directory</button></div></div></Card></>;
}

function SubjectsPage({ data, loading, page, setPage, setForm, setPageError }) {
  const inspect = async (item) => { try { setForm({ entity: 'subject', mode: 'edit', values: await developerAPI.getSubject(item.id) }); } catch (error) { setPageError(error.message || 'Subject details could not be loaded.'); } };
  return <><SectionTitle eyebrow="Content structure" title="Subjects" description="Manage supported subject metadata. Deactivation preserves the subject and all related content." actions={<button className={buttonClass} onClick={() => setForm({ entity: 'subject', mode: 'create', values: {} })}><Plus className="h-4 w-4" />New subject</button>} /><Card><DataTable headers={['Name', 'ID', 'Icon', 'Chapters', 'Status', '']} loading={loading} empty="No subjects found.">{data.items?.map((item) => <tr key={item.id} className="border-b border-slate-900"><td className="px-3 py-3 font-semibold text-white">{item.name}</td><td className="px-3 py-3 font-mono text-xs text-slate-500">{item.id}</td><td className="px-3 py-3">{item.icon}</td><td className="px-3 py-3">{item.chapters_count}</td><td className="px-3 py-3"><StatusPill positive={item.is_active}>{item.is_active ? 'Active' : 'Inactive'}</StatusPill></td><td className="px-3 py-3"><button className="text-emerald-300" onClick={() => inspect(item)}>Inspect / edit</button></td></tr>)}</DataTable><Pager page={page} total={data.total || 0} limit={100} onPage={setPage} /></Card></>;
}

function ChaptersPage({ data, subjects, loading, page, setPage, setForm, setPageError }) {
  const subjectMap = useMemo(() => Object.fromEntries(subjects.map((item) => [item.id, item.name])), [subjects]);
  const inspect = async (item) => { try { setForm({ entity: 'chapter', mode: 'edit', values: await developerAPI.getChapter(item.id) }); } catch (error) { setPageError(error.message || 'Chapter details could not be loaded.'); } };
  return <><SectionTitle eyebrow="Content structure" title="Chapters" description="Global active/locked state and individual student entitlements are separate. Price changes apply to future purchases." actions={<button className={buttonClass} onClick={() => setForm({ entity: 'chapter', mode: 'create', values: {} })}><Plus className="h-4 w-4" />New chapter</button>} /><Card><DataTable headers={['Chapter', 'Subject', 'Order', 'Difficulty', 'Questions', 'Availability', 'Price', '']} loading={loading} empty="No chapters found.">{data.items?.map((item) => <tr key={item.id} className="border-b border-slate-900"><td className="px-3 py-3"><p className="font-semibold text-white">{item.name}</p><p className="font-mono text-xs text-slate-600">{item.id}</p></td><td className="px-3 py-3">{subjectMap[item.subject_id] || item.subject_id}</td><td className="px-3 py-3">{item.order_index}</td><td className="px-3 py-3">{item.difficulty}</td><td className="px-3 py-3">{item.questions_count}</td><td className="px-3 py-3"><StatusPill positive={item.is_active && !item.is_locked}>{!item.is_active ? 'Inactive' : item.is_locked ? 'Locked globally' : 'Active · free'}</StatusPill></td><td className="px-3 py-3">{item.unlock_cost} coins</td><td className="px-3 py-3"><button className="text-emerald-300" onClick={() => inspect(item)}>Inspect / edit</button></td></tr>)}</DataTable><Pager page={page} total={data.total || 0} limit={200} onPage={setPage} /></Card></>;
}

function QuestionsPage({ data, subjects, chapters, loading, page, setPage, filters, setFilters, onReload, busy, onMutate, selectedQuestion, setSelectedQuestion, setForm, versions, setVersions, setPageError }) {
  const [expandedVersion, setExpandedVersion] = useState(null);
  const chapterMap = useMemo(() => Object.fromEntries(chapters.map((item) => [item.id, item.name])), [chapters]);
  const loadQuestion = async (id) => {
    try { const [question, versionHistory] = await Promise.all([developerAPI.getQuestion(id), developerAPI.getQuestionVersions(id)]); setSelectedQuestion(question); setVersions(versionHistory); setExpandedVersion(null); }
    catch (error) { setPageError(error.message || 'Question details could not be loaded.'); }
  };
  const openForm = (mode) => {
    setVersions(null);
    if (mode === 'create') setForm({ entity: 'question', mode, values: { difficulty: 'Easy', points: 10, time_limit: 30, correct_answer: 0, is_active: true }, chapters });
    else setForm({ entity: 'question', mode, values: selectedQuestion || {}, chapters });
  };
  return <><SectionTitle eyebrow="Question bank" title="Questions" description="Edits create immutable versions; existing quiz snapshots keep their original grading content." actions={<button className={buttonClass} onClick={() => openForm('create')}><Plus className="h-4 w-4" />New question</button>} />
    <Card><div className="mb-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-5"><Field label="Search"><input className={inputClass} value={filters.search} onChange={(event) => { setPage(1); setFilters({ ...filters, search: event.target.value }); }} /></Field><Field label="Subject"><select className={inputClass} value={filters.subject_id} onChange={(event) => { setPage(1); setFilters({ ...filters, subject_id: event.target.value, chapter_id: '' }); }}><option value="">All subjects</option>{subjects.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></Field><Field label="Chapter"><select className={inputClass} value={filters.chapter_id} onChange={(event) => { setPage(1); setFilters({ ...filters, chapter_id: event.target.value }); }}><option value="">All chapters</option>{chapters.filter((item) => !filters.subject_id || item.subject_id === filters.subject_id).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></Field><Field label="Difficulty"><select className={inputClass} value={filters.difficulty} onChange={(event) => { setPage(1); setFilters({ ...filters, difficulty: event.target.value }); }}><option value="">All difficulties</option>{['Easy', 'Medium', 'Hard'].map((value) => <option key={value}>{value}</option>)}</select></Field><Field label="Status"><select className={inputClass} value={filters.active} onChange={(event) => { setPage(1); setFilters({ ...filters, active: event.target.value }); }}><option value="">All</option><option value="active">Active</option><option value="inactive">Inactive</option></select></Field></div>
      <DataTable headers={['Question', 'Chapter', 'Difficulty', 'Version', 'Status', '']} loading={loading} empty="No questions match these filters.">{data.items?.map((item) => <tr key={item.id} className="border-b border-slate-900"><td className="max-w-xl px-3 py-3"><button className="text-left font-medium text-white hover:text-emerald-300" onClick={() => loadQuestion(item.id)}>{item.question}</button><p className="mt-1 font-mono text-xs text-slate-600">{item.id}</p></td><td className="px-3 py-3">{chapterMap[item.chapter_id] || item.chapter_id}</td><td className="px-3 py-3">{item.difficulty}</td><td className="px-3 py-3">v{item.version}</td><td className="px-3 py-3"><StatusPill positive={item.is_active}>{item.is_active ? 'Active' : 'Inactive'}</StatusPill></td><td className="px-3 py-3"><button className="text-emerald-300" onClick={() => loadQuestion(item.id)}>Inspect</button></td></tr>)}</DataTable><Pager page={page} total={data.total || 0} limit={PAGE_SIZE} onPage={setPage} />
    </Card>
    {selectedQuestion && <Card className="mt-5"><div className="flex flex-col justify-between gap-3 sm:flex-row"><div><p className="text-xs uppercase tracking-widest text-emerald-400">Question detail</p><h2 className="mt-1 text-lg font-semibold">{selectedQuestion.question}</h2><p className="mt-1 font-mono text-xs text-slate-500">{selectedQuestion.id} · Version {selectedQuestion.version}</p></div><div className="flex gap-2"><button className={secondaryClass} disabled={busy} onClick={() => { setForm({ entity: 'question', mode: 'edit', values: selectedQuestion }); }}>Edit new version</button><button className={secondaryClass} disabled={busy} onClick={async () => {
      const active = !selectedQuestion.is_active;
      const reason = window.prompt(`Reason to ${active ? 'activate' : 'deactivate'} this question (10+ characters):`);
      if (!reason || reason.trim().length < 10) return;
      try { const payload = { reason: reason.trim(), idempotency_key: newKey() }; const request = (body) => developerAPI.setQuestionActive(selectedQuestion.id, active, body); await onMutate(active ? 'Question activation' : 'Question deactivation', payload, request, async () => { await onReload(); await loadQuestion(selectedQuestion.id); }); } catch (error) { setPageError(error.message); }
    }}>{selectedQuestion.is_active ? 'Deactivate' : 'Activate'}</button></div></div>
      <div className="mt-4 grid gap-4 md:grid-cols-2"><div className="rounded-xl border border-slate-800 p-4"><h3 className="mb-2 font-semibold">Options & answer key</h3><ol className="list-inside list-decimal space-y-1 text-sm text-slate-300">{selectedQuestion.options?.map((option, index) => <li key={`${index}-${option}`} className={index === selectedQuestion.correct_answer ? 'text-emerald-300' : ''}>{option}{index === selectedQuestion.correct_answer ? ' · Correct' : ''}</li>)}</ol><p className="mt-3 text-sm text-slate-400">Explanation: {selectedQuestion.explanation || 'Unavailable'}</p></div><div className="rounded-xl border border-slate-800 p-4"><h3 className="mb-2 font-semibold">Version history</h3>{versions?.versions?.length ? <div className="max-h-[32rem] space-y-2 overflow-auto">{versions.versions.map((item) => <div key={`${item.question_id}-${item.version}`} className="rounded-lg bg-slate-900 p-3 text-sm"><div className="flex flex-wrap justify-between gap-2"><strong>Version {item.version} {item.version === selectedQuestion.version ? '· Current' : '· Historical'}</strong><span className="text-xs text-slate-500">{dateText(item.version_created_at)}</span></div><p className="mt-1 line-clamp-2 text-slate-400">{item.question}</p><p className="mt-1 text-xs text-slate-600">{item.origin || 'Versioned snapshot'} · previous versions are read-only</p><button className="mt-2 text-xs font-semibold text-emerald-300" onClick={() => setExpandedVersion(expandedVersion === item.version ? null : item.version)}>{expandedVersion === item.version ? 'Hide snapshot' : 'View snapshot'}</button>{expandedVersion === item.version && <div className="mt-3 border-t border-slate-800 pt-3"><ol className="list-inside list-decimal space-y-1 text-slate-300">{item.options?.map((option, index) => <li key={`${item.version}-${index}`} className={index === item.correct_answer ? 'text-emerald-300' : ''}>{option}{index === item.correct_answer ? ' · Correct' : ''}</li>)}</ol><p className="mt-2 text-slate-400">Explanation: {item.explanation || 'Unavailable'}</p></div>}</div>)}</div> : <p className="text-sm text-slate-500">{versions?.history_status === 'legacy_baseline_not_recorded' ? 'Legacy baseline not recorded yet; the first edit will preserve the baseline.' : 'No version records returned.'}</p>}</div></div>
    </Card>}
  </>;
}

function ContentFormModal({ form, onClose, onSubmit, busy, blocked, setPageError }) {
  const [values, setValues] = useState(form.values || {});
  const [reason, setReason] = useState('');
  const [imageUploading, setImageUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [imageError, setImageError] = useState('');
  const [localImagePreview, setLocalImagePreview] = useState('');
  const imageFileInput = useRef(null);
  const localPreviewRef = useRef('');
  const entity = form.entity;
  const editing = form.mode === 'edit';
  const title = `${editing ? 'Edit' : 'Create'} ${entity}`;
  const update = (key, value) => setValues((current) => ({ ...current, [key]: value }));
  useEffect(() => () => {
    if (localPreviewRef.current) URL.revokeObjectURL(localPreviewRef.current);
  }, []);
  const releaseLocalPreview = () => {
    if (localPreviewRef.current) URL.revokeObjectURL(localPreviewRef.current);
    localPreviewRef.current = '';
    setLocalImagePreview('');
  };
  const uploadSelectedImage = async (file) => {
    if (!file) return;
    setImageError('');
    if (file.size > 5 * 1024 * 1024) {
      setImageError('Images must be 5 MB or smaller.');
      return;
    }
    releaseLocalPreview();
    const localUrl = URL.createObjectURL(file);
    localPreviewRef.current = localUrl;
    setLocalImagePreview(localUrl);
    setImageUploading(true);
    setUploadProgress(0);
    try {
      const uploaded = await developerAPI.uploadQuestionImage(file, (event) => {
        if (event.total) setUploadProgress(Math.min(100, Math.round((event.loaded / event.total) * 100)));
      });
      update('image_url', uploaded.image_url);
      releaseLocalPreview();
      setLocalImagePreview(resolveQuestionImageUrl(uploaded.image_url));
      setUploadProgress(100);
    } catch (error) {
      setImageError(error.message || 'Image upload failed. The existing image value was preserved.');
    } finally {
      setImageUploading(false);
    }
  };
  const removeQuestionImage = () => {
    update('image_url', '');
    setImageError('');
    releaseLocalPreview();
    if (imageFileInput.current) imageFileInput.current.value = '';
  };
  const submit = async () => {
    if (reason.trim().length < 10) { setPageError('A meaningful reason of at least 10 characters is required.'); return; }
    let payload;
    try { payload = { reason: reason.trim(), idempotency_key: newKey() }; }
    catch (error) { setPageError(error.message); return; }
    let request;
    if (entity === 'subject') {
      const fields = editing ? ['name', 'icon', 'color', 'description', 'is_active'] : ['name', 'icon', 'color', 'description', 'is_active'];
      fields.forEach((key) => { if (values[key] !== undefined && (editing ? values[key] !== form.values[key] : true)) payload[key] = key === 'description' && values[key] === '' ? null : values[key]; });
      request = (body) => editing ? developerAPI.updateSubject(form.values.id, body) : developerAPI.createSubject(body);
    } else if (entity === 'chapter') {
      const fields = editing ? ['name', 'description', 'difficulty', 'order_index', 'is_active', 'is_locked', 'unlock_cost'] : ['subject_id', 'name', 'description', 'difficulty', 'order_index', 'is_active', 'is_locked', 'unlock_cost'];
      fields.forEach((key) => { if (values[key] !== undefined && (editing ? values[key] !== form.values[key] : true)) payload[key] = ['order_index', 'unlock_cost'].includes(key) ? Number(values[key]) : key === 'description' && values[key] === '' ? null : values[key]; });
      request = (body) => editing ? developerAPI.updateChapter(form.values.id, body) : developerAPI.createChapter(body);
    } else {
      const fields = editing ? ['question', 'options', 'correct_answer', 'points', 'time_limit', 'difficulty', 'explanation', 'image_url'] : ['chapter_id', 'question', 'options', 'correct_answer', 'points', 'time_limit', 'difficulty', 'explanation', 'image_url', 'is_active'];
      fields.forEach((key) => { if (values[key] !== undefined && (editing ? values[key] !== form.values[key] : true)) payload[key] = ['correct_answer', 'points', 'time_limit'].includes(key) ? Number(values[key]) : key === 'options' && typeof values[key] === 'string' ? values[key].split('\n').map((item) => item.trim()).filter(Boolean) : ['explanation', 'image_url'].includes(key) && values[key] === '' ? null : values[key]; });
      request = (body) => editing ? developerAPI.updateQuestion(form.values.id, body) : developerAPI.createQuestion(body);
    }
    if (editing && Object.keys(payload).every((key) => ['reason', 'idempotency_key'].includes(key))) { setPageError('Change at least one supported field before saving.'); return; }
    await onSubmit(payload, request, `${title} ${entity}`);
  };
  const changedConsequentially = editing && (entity === 'chapter' && ['is_active', 'is_locked', 'unlock_cost'].some((key) => values[key] !== form.values[key]) || entity === 'subject' && values.is_active !== form.values.is_active);
  const showConfirm = async () => {
    const message = entity === 'subject'
      ? 'Deactivating a subject may affect student visibility and quiz access. Associated chapters, questions, progress and attempts are preserved. Continue?'
      : 'This changes global chapter availability or future purchase pricing. Individual entitlements and historical records are not edited. Continue?';
    if (changedConsequentially && !window.confirm(message)) return;
    await submit();
  };

  return <div className="fixed inset-0 z-[90] overflow-y-auto bg-black/75 p-3 sm:p-8"><div className="mx-auto my-4 w-full max-w-3xl rounded-2xl border border-emerald-900/50 bg-slate-950 p-5 shadow-2xl sm:p-7"><div className="flex items-center justify-between"><div><p className="text-xs uppercase tracking-widest text-emerald-400">Developer content</p><h2 className="mt-1 text-xl font-bold">{title}{entity === 'question' && editing ? ' · creates a new version' : ''}</h2></div><button className="text-slate-400 hover:text-white" onClick={onClose}><X className="h-5 w-5" /></button></div>
    <div className="mt-5 grid gap-4 sm:grid-cols-2">
      {entity === 'subject' && <>
        <Field label="Name"><input className={inputClass} value={values.name || ''} onChange={(event) => update('name', event.target.value)} /></Field><Field label="Icon"><input className={inputClass} value={values.icon || ''} onChange={(event) => update('icon', event.target.value)} /></Field><Field label="Color"><input className={inputClass} value={values.color || ''} onChange={(event) => update('color', event.target.value)} /></Field><Field label="Description"><textarea className={inputClass} rows="3" value={values.description || ''} onChange={(event) => update('description', event.target.value)} /></Field><Field label="Active"><select className={inputClass} value={String(values.is_active ?? true)} onChange={(event) => update('is_active', event.target.value === 'true')}><option value="true">Active</option><option value="false">Inactive</option></select></Field>
      </>}
      {entity === 'chapter' && <>
        {!editing && <Field label="Parent subject"><select className={inputClass} value={values.subject_id || ''} onChange={(event) => update('subject_id', event.target.value)}><option value="">Choose subject</option>{form.subjects?.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></Field>}
        <Field label="Chapter name"><input className={inputClass} value={values.name || ''} onChange={(event) => update('name', event.target.value)} /></Field><Field label="Description"><textarea className={inputClass} rows="3" value={values.description || ''} onChange={(event) => update('description', event.target.value)} /></Field><Field label="Difficulty"><select className={inputClass} value={values.difficulty || 'Easy'} onChange={(event) => update('difficulty', event.target.value)}>{['Easy', 'Medium', 'Hard'].map((item) => <option key={item}>{item}</option>)}</select></Field><Field label="Display order"><input className={inputClass} type="number" min="0" max="1000000" value={values.order_index ?? 0} onChange={(event) => update('order_index', event.target.value)} /></Field><Field label="Unlock price (Cramcoins)"><input className={inputClass} type="number" min="0" max="1000000000" value={values.unlock_cost ?? 0} onChange={(event) => update('unlock_cost', event.target.value)} /></Field><Field label="Active"><select className={inputClass} value={String(values.is_active ?? true)} onChange={(event) => update('is_active', event.target.value === 'true')}><option value="true">Active</option><option value="false">Inactive</option></select></Field><Field label="Global access"><select className={inputClass} value={String(values.is_locked ?? false)} onChange={(event) => update('is_locked', event.target.value === 'true')}><option value="false">Globally free</option><option value="true">Locked · requires purchase</option></select></Field>{editing && <p className="self-end text-xs text-slate-500">Parent subject cannot be reassigned. Current question count: {form.values.questions_count ?? 'Unavailable'}.</p>}
      </>}
      {entity === 'question' && <>
        {!editing && <Field label="Chapter"><select className={inputClass} value={values.chapter_id || ''} onChange={(event) => update('chapter_id', event.target.value)}><option value="">Choose chapter</option>{form.chapters?.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></Field>}
        <Field label="Question text" className="sm:col-span-2"><textarea className={inputClass} rows="4" maxLength="5000" value={values.question || ''} onChange={(event) => update('question', event.target.value)} /></Field>
        <Field label="Answer options · one per line" className="sm:col-span-2"><textarea className={inputClass} rows="4" value={Array.isArray(values.options) ? values.options.join('\n') : values.options || ''} onChange={(event) => update('options', event.target.value)} /></Field>
        <Field label="Correct option index (starts at 0)"><input className={inputClass} type="number" min="0" value={values.correct_answer ?? 0} onChange={(event) => update('correct_answer', event.target.value)} /></Field>
        <Field label="Difficulty"><select className={inputClass} value={values.difficulty || 'Easy'} onChange={(event) => update('difficulty', event.target.value)}>{['Easy', 'Medium', 'Hard'].map((item) => <option key={item}>{item}</option>)}</select></Field>
        <Field label="Points"><input className={inputClass} type="number" min="1" max="1000000" value={values.points ?? 10} onChange={(event) => update('points', event.target.value)} /></Field>
        <Field label="Time limit (seconds)"><input className={inputClass} type="number" min="10" max="3600" value={values.time_limit ?? 30} onChange={(event) => update('time_limit', event.target.value)} /></Field>
        <Field label="Explanation"><textarea className={inputClass} rows="3" maxLength="5000" value={values.explanation || ''} onChange={(event) => update('explanation', event.target.value)} /></Field>
        <Field label="Image or media URL" className="sm:col-span-2">
          <input className={inputClass} type="url" maxLength="2048" value={values.image_url || ''} onChange={(event) => { releaseLocalPreview(); update('image_url', event.target.value); setImageError(''); }} />
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <input ref={imageFileInput} type="file" accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp" className="hidden" disabled={imageUploading || busy} onChange={(event) => { uploadSelectedImage(event.target.files?.[0]); event.target.value = ''; }} />
            <button type="button" className={secondaryClass} disabled={imageUploading || busy} onClick={() => imageFileInput.current?.click()}>
              {imageUploading ? <><LoaderCircle className="h-4 w-4 animate-spin" />Uploading {uploadProgress}%</> : values.image_url ? 'Replace image' : 'Upload image'}
            </button>
            {values.image_url && <button type="button" className={secondaryClass} disabled={imageUploading || busy} onClick={removeQuestionImage}>Remove image</button>}
            <span className="text-xs text-slate-500">JPEG, PNG, or WebP · max 5 MB</span>
          </div>
          {imageUploading && <div className="mt-2 h-1.5 overflow-hidden rounded bg-slate-800"><div className="h-full bg-emerald-500 transition-all" style={{ width: `${uploadProgress}%` }} /></div>}
          {imageError && <div role="alert" className="mt-2 flex items-start justify-between gap-3 text-sm text-rose-300"><span>{imageError}</span><button type="button" className="underline" onClick={() => setImageError('')}>Dismiss</button></div>}
          {(localImagePreview || values.image_url) && <div className="mt-3 rounded-lg border border-slate-800 bg-slate-900 p-3"><img src={localImagePreview || resolveQuestionImageUrl(values.image_url)} alt="Question image preview" className="max-h-56 max-w-full rounded object-contain" onError={(event) => { event.currentTarget.style.display = 'none'; setImageError('Image preview could not be loaded. The image value has not been removed.'); }} /></div>}
        </Field>
        {!editing && <Field label="Active"><select className={inputClass} value={String(values.is_active ?? true)} onChange={(event) => update('is_active', event.target.value === 'true')}><option value="true">Active</option><option value="false">Inactive</option></select></Field>}
      </>}
      <Field label="Reason (required, at least 10 characters)" className="sm:col-span-2"><textarea className={inputClass} rows="2" maxLength="500" value={reason} onChange={(event) => setReason(event.target.value)} /></Field>
    </div>
    <div className="mt-5 flex flex-wrap justify-end gap-3"><button className={secondaryClass} disabled={busy || imageUploading} onClick={onClose}>Cancel</button><button className={buttonClass} disabled={busy || imageUploading || blocked} onClick={showConfirm}>{busy && <LoaderCircle className="h-4 w-4 animate-spin" />}{editing ? 'Save changes' : `Create ${entity}`}</button></div>
  </div></div>;
}
