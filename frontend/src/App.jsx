import React, { lazy, Suspense, useState, useEffect, useCallback } from 'react';
import './App.css';
import { Toaster } from './components/ui/toaster';
import { toast } from './hooks/use-toast';

import Header from './components/Header';
import AuthForm from './components/AuthForm';
import Dashboard from './components/Dashboard';
import QuizInterface from './components/QuizInterface';
import QuizResults from './components/QuizResults';
import Leaderboard from './components/Leaderboard';
import Profile from './components/Profile';
import SettingsPage from './components/SettingsPage';
import ContactForm from './components/ContactForm';
import Bootloader from './components/Bootloader';

import { authAPI, developerAPI } from './services/api';
import { readPendingDeletion } from './services/accountDeletionRecovery.mjs';
import {
  clearPersistedAuthentication,
  initializeClientSession,
  persistAuthenticatedView,
  verifyRestoredSession,
} from './services/sessionStartup.mjs';
import { scheduleBootloaderCompletion } from './services/bootloader.mjs';
const DeveloperDashboard = lazy(() => import('./components/DeveloperDashboard'));

const initialClientSession = (() => {
  if (typeof window === 'undefined') return { user: null, view: 'auth', restoring: false };
  try {
    return initializeClientSession(window.sessionStorage, window.localStorage);
  } catch {
    return { user: null, view: 'auth', restoring: false };
  }
})();

const normalizeUser = (data) => {
  if (!data) return null;
  return {
    id: data.id,
    email: data.email,
    profilePictureUrl: data.profile_picture_url ?? data.profilePictureUrl ?? null,
    inGameName: data.in_game_name || data.inGameName || '',
    cramcoins: data.cramcoins ?? 0,
    level: data.level || 'Novice',
    levelProgressionPoints: data.level_progression_points ?? data.levelProgressionPoints ?? 0,
    levelBaseline: data.level_baseline || data.levelBaseline || data.level || 'Novice',
    levelBaselinePoints: data.level_baseline_points ?? data.levelBaselinePoints ?? data.level_progression_points ?? 0,
    totalQuestions: data.total_questions ?? data.totalQuestions ?? 0,
    correctAnswers: data.correct_answers ?? data.correctAnswers ?? 0,
    accuracy: data.accuracy ?? 0,
    streak: data.streak ?? 0,
    bestStreak: data.best_streak ?? data.bestStreak ?? 0,
    totalTime: data.total_time || data.totalTime || '0m',
    joinDate: data.join_date || data.joinDate || new Date().toISOString().split('T')[0],
    lastLogin: data.last_login || data.lastLogin || null,
    achievements: data.achievements || [],
    unlockedChapters: data.unlocked_chapters || data.unlockedChapters || [],
    isGuest: data.isGuest || false,
  };
};

function App() {
  const [bootloaderVisible, setBootloaderVisible] = useState(true);
  const [currentView, setCurrentView] = useState(initialClientSession.view);
  const [user, setUser] = useState(initialClientSession.user);
  const [sessionReady, setSessionReady] = useState(!initialClientSession.restoring);
  const [quizData, setQuizData] = useState(null);
  const [quizResults, setQuizResults] = useState(null);
  const [developerAccess, setDeveloperAccess] = useState('unverified');
  const [deletionRecovery, setDeletionRecovery] = useState(false);
  const [rewardUnreadCount, setRewardUnreadCount] = useState(0);
  const currentUserId = user?.id;
  const currentUserIsGuest = user?.isGuest;

  useEffect(() => {
    if (!bootloaderVisible) return undefined;
    return scheduleBootloaderCompletion(() => setBootloaderVisible(false));
  }, [bootloaderVisible]);

  // A tab reload may restore cached session data, but protected views remain
  // hidden until the backend confirms that the token is still valid.
  useEffect(() => {
    if (!initialClientSession.restoring) return undefined;
    let active = true;
    verifyRestoredSession(() => authAPI.getProfile(), localStorage)
      .then((result) => {
        if (!active) return;
        if (!result.valid) {
          setUser(null);
          setDeveloperAccess('unverified');
          setDeletionRecovery(false);
          setCurrentView('auth');
          return;
        }
        const normalized = normalizeUser(result.profile);
        setUser(normalized);
        localStorage.setItem('cramspace_user', JSON.stringify(normalized));
      })
      .finally(() => { if (active) setSessionReady(true); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    persistAuthenticatedView(
      window.sessionStorage,
      currentView,
      Boolean(user && !user.isGuest),
    );
  }, [currentView, user]);

  // Developer capability is verified against the backend for this live session;
  // local profile flags never grant access.
  useEffect(() => {
    let active = true;
    if (!currentUserId || currentUserIsGuest || !localStorage.getItem('cramspace_token')) return () => { active = false; };
    developerAPI.verify()
      .then(() => { if (active) setDeveloperAccess('verified'); })
      .catch((error) => {
        if (active) setDeveloperAccess(error.status === 403 ? 'denied' : 'unavailable');
      });
    return () => { active = false; };
  }, [currentUserId, currentUserIsGuest]);

  useEffect(() => {
    let active = true;
    if (!currentUserId || currentUserIsGuest || !localStorage.getItem('cramspace_token')) {
      return () => { active = false; };
    }
    authAPI.getMyLeaderboardRewards(1, 0)
      .then((result) => { if (active) setRewardUnreadCount(result.unread_count || 0); })
      .catch(() => { if (active) setRewardUnreadCount(0); });
    return () => { active = false; };
  }, [currentUserId, currentUserIsGuest]);

  useEffect(() => {
    if (user && !user.isGuest) {
      localStorage.setItem('cramspace_user', JSON.stringify(user));
    }
  }, [user]);

  const handleUpdateUser = (updatedUser) => {
    setUser(normalizeUser(updatedUser));
  };

  const refreshUserProfile = async () => {
    const freshProfile = await authAPI.getProfile();
    const normalized = normalizeUser(freshProfile);
    setUser(normalized);
    localStorage.setItem('cramspace_user', JSON.stringify(normalized));
    return normalized;
  };

  const handleLogin = async (email, password) => {
    try {
      const response = await authAPI.login(email, password);
      localStorage.setItem('cramspace_token', response.access_token);
      const normalized = normalizeUser(response.user);
      localStorage.setItem('cramspace_user', JSON.stringify(normalized));
      setUser(normalized);
      setDeveloperAccess('checking');
      let pendingDeletion = null;
      try { pendingDeletion = readPendingDeletion(window.sessionStorage, normalized.id); } catch { /* Keep login usable when session storage is unavailable. */ }
      setDeletionRecovery(Boolean(pendingDeletion));
      setCurrentView(pendingDeletion ? 'settings' : 'dashboard');
      toast({ title: "Welcome back!", description: `Hello ${normalized.inGameName}, ready to continue learning?` });
    } catch (error) {
      const message = error.response?.data?.detail || 'Login failed. Please try again.';
      throw new Error(message);
    }
  };

  const handleGuestMode = () => {
    const guestUser = normalizeUser({
      inGameName: 'Guest_' + Math.random().toString(36).substr(2, 6),
      email: 'guest@cramspace.com',
      cramcoins: 100,
      level: 'Novice',
      totalQuestions: 0,
      correctAnswers: 0,
      accuracy: 0,
      streak: 0,
      totalTime: '0m',
      joinDate: new Date().toISOString().split('T')[0],
      achievements: [],
      isGuest: true,
    });
    setUser(guestUser);
    setRewardUnreadCount(0);
    setDeveloperAccess('unverified');
    setDeletionRecovery(false);
    setCurrentView('dashboard');
    toast({ title: "Welcome Guest!", description: `Playing as ${guestUser.inGameName}. Progress won't be saved permanently.` });
  };

  const handleSignup = async (email, password, inGameName) => {
    try {
      return await authAPI.register(email, password, inGameName);
    } catch (error) {
      const message = error.response?.data?.detail || error.message || 'Registration could not be started.';
      throw new Error(message);
    }
  };

  const handleVerifyRegistration = async (registrationId, otp) => {
    try {
      const response = await authAPI.verifyRegistration(registrationId, otp);
      localStorage.setItem('cramspace_token', response.access_token);
      const normalized = normalizeUser(response.user);
      localStorage.setItem('cramspace_user', JSON.stringify(normalized));
      setUser(normalized);
      setDeveloperAccess('checking');
      setCurrentView('dashboard');
      toast({ title: "Welcome to Cramspace!", description: `Account created successfully. Welcome ${normalized.inGameName}!` });
    } catch (error) {
      const message = error.response?.data?.detail || error.message || 'Verification failed. Please try again.';
      throw new Error(message);
    }
  };

  const handleResendRegistrationOtp = useCallback((registrationId) => authAPI.resendRegistrationOtp(registrationId), []);
  const handleRecoverRegistration = useCallback((registrationId) => authAPI.recoverRegistration(registrationId), []);

  const handleLogout = () => {
    clearPersistedAuthentication(localStorage);
    setUser(null);
    setRewardUnreadCount(0);
    setQuizData(null);
    setQuizResults(null);
    setDeveloperAccess('unverified');
    setCurrentView('auth');
    toast({ title: "Logged out", description: "Your progress has been saved. See you next time!" });
  };

  const handleStartQuiz = (subjectId, chapterId) => {
    setQuizData({ subjectId, chapterId });
    setCurrentView('quiz');
  };

  const handleQuizComplete = async (results) => {
    setQuizResults(results);
    setCurrentView('results');
    let showCompletionToast = !user || user.isGuest;

    if (user && !user.isGuest) {
      try {
        await refreshUserProfile();
        showCompletionToast = true;
      } catch {
        toast({
          title: "Quiz completed",
          description: "Your result was received, but the profile balance could not be refreshed.",
          variant: "destructive"
        });
      }
    } else {
      setUser(prev => ({
        ...prev,
        cramcoins: prev.cramcoins + (results.score || 0),
        totalQuestions: prev.totalQuestions + (results.totalQuestions || 0),
        correctAnswers: prev.correctAnswers + (results.correctAnswers || 0),
        accuracy: prev.totalQuestions + (results.totalQuestions || 0) > 0
          ? ((prev.correctAnswers + (results.correctAnswers || 0)) / (prev.totalQuestions + (results.totalQuestions || 0)) * 100)
          : 0,
      }));
    }

    if (showCompletionToast) {
      toast({
        title: "Quiz Completed!",
        description: `You earned ${(results.cramcoins_earned || results.score || 0) + (results.bonus_coins || 0)} Cramcoins!`,
      });
    }
  };

  const handleExitQuiz = () => {
    setQuizData(null);
    setCurrentView('dashboard');
  };

  const handleReturnHome = () => setCurrentView('dashboard');
  const handleRetryQuiz = () => { if (quizData) setCurrentView('quiz'); };
  const handleViewLeaderboard = () => setCurrentView('leaderboard');
  const handleViewProfile = () => setCurrentView('profile');
  const handleViewSettings = () => setCurrentView('settings');
  const handleContactUs = () => setCurrentView('contact');
  const handleBackToDashboard = () => setCurrentView('dashboard');
  const handleBackToProfile = () => setCurrentView('profile');
  const handleOpenDeveloper = async () => {
    if (!user || user.isGuest) return;
    setDeveloperAccess('checking');
    try {
      await developerAPI.verify();
      setDeveloperAccess('verified');
      setCurrentView('developer');
    } catch (error) {
      setDeveloperAccess(error.status === 403 ? 'denied' : 'unavailable');
      toast({
        title: error.status === 403 ? 'Developer access denied' : 'Developer tools unavailable',
        description: error.status === 403
          ? 'This account is not authorized to use developer tools.'
          : 'The server could not confirm developer access. Please try again later.',
        variant: 'destructive',
      });
      setCurrentView('dashboard');
    }
  };

  const headerProps = {
    user, onLogout: handleLogout, onProfileClick: handleViewProfile,
    onSettingsClick: handleViewSettings,
    onDeveloperClick: handleOpenDeveloper, canOpenDeveloper: developerAccess === 'verified',
    rewardUnreadCount,
  };

  const handleProfilePictureChange = (profilePictureUrl) => {
    setUser((current) => current ? { ...current, profilePictureUrl } : current);
  };

  const handleCramcoinBalanceChange = (cramcoins) => {
    setUser((current) => current ? { ...current, cramcoins } : current);
  };

  const handleAccountDeleted = () => {
    clearPersistedAuthentication(localStorage);
    setUser(null);
    setRewardUnreadCount(0);
    setDeveloperAccess('unverified');
    setDeletionRecovery(false);
    setCurrentView('auth');
    toast({ title: 'Account deleted', description: 'Your account and personal learning data have been permanently deleted.' });
  };

  const renderCurrentView = () => {
    if (!user && currentView !== 'auth') {
      return <AuthForm onLogin={handleLogin} onSignup={handleSignup} onVerifyRegistration={handleVerifyRegistration} onResendRegistrationOtp={handleResendRegistrationOtp} onRecoverRegistration={handleRecoverRegistration} onGuestMode={handleGuestMode} />;
    }

    switch (currentView) {
      case 'auth':
        return <AuthForm onLogin={handleLogin} onSignup={handleSignup} onVerifyRegistration={handleVerifyRegistration} onResendRegistrationOtp={handleResendRegistrationOtp} onRecoverRegistration={handleRecoverRegistration} onGuestMode={handleGuestMode} />;

      case 'dashboard':
        return (
          <>
            <Header {...headerProps} />
            {developerAccess === 'unavailable' && user && !user.isGuest && (
              <div role="status" className="mx-auto mt-4 max-w-7xl rounded-lg border border-amber-800/50 bg-amber-950/20 px-4 py-3 text-sm text-amber-100">
                Private developer tools are hidden because the backend could not verify access.
              </div>
            )}
            <Dashboard user={user} onStartQuiz={handleStartQuiz} onViewLeaderboard={handleViewLeaderboard} onViewProfile={handleViewProfile} onUpdateUser={handleUpdateUser} onRefreshUserProfile={refreshUserProfile} />
          </>
        );

      case 'developer':
        if (!user || user.isGuest || developerAccess !== 'verified') {
          return <><Header {...headerProps} /><Dashboard user={user} onStartQuiz={handleStartQuiz} onViewLeaderboard={handleViewLeaderboard} onViewProfile={handleViewProfile} onUpdateUser={handleUpdateUser} onRefreshUserProfile={refreshUserProfile} /></>;
        }
        return (
          <Suspense fallback={<div className="min-h-screen bg-slate-950 p-8 text-center text-slate-300">Loading developer tools…</div>}>
            <DeveloperDashboard user={user} onReturnToStudent={() => setCurrentView('dashboard')} onLogout={handleLogout} onRefreshProfile={refreshUserProfile} />
          </Suspense>
        );

      case 'quiz':
        return <QuizInterface subjectId={quizData?.subjectId} chapterId={quizData?.chapterId} onExit={handleExitQuiz} onComplete={handleQuizComplete} user={user} />;

      case 'results':
        return <QuizResults results={quizResults} onReturnHome={handleReturnHome} onRetryQuiz={handleRetryQuiz} onViewLeaderboard={handleViewLeaderboard} />;

      case 'leaderboard':
        return (
          <>
            <Header {...headerProps} />
            <Leaderboard currentUser={user} onBack={handleBackToDashboard} />
          </>
        );

      case 'profile':
        return (
          <>
            <Header {...headerProps} />
            <Profile user={user} onBack={handleBackToDashboard} onContactUs={handleContactUs} />
          </>
        );

      case 'settings':
        return (
          <>
            <Header {...headerProps} />
            <SettingsPage user={user} onBack={handleBackToDashboard} onProfilePictureChange={handleProfilePictureChange} onAccountDeleted={handleAccountDeleted} onCramcoinBalanceChange={handleCramcoinBalanceChange} rewardUnreadCount={rewardUnreadCount} onRewardUnreadCountChange={setRewardUnreadCount} recoverDeletion={deletionRecovery} />
          </>
        );

      case 'contact':
        return (
          <>
            <Header {...headerProps} />
            <ContactForm userInGameName={user?.inGameName} onBack={handleBackToProfile} />
          </>
        );

      default:
        return <AuthForm onLogin={handleLogin} onSignup={handleSignup} onVerifyRegistration={handleVerifyRegistration} onResendRegistrationOtp={handleResendRegistrationOtp} onRecoverRegistration={handleRecoverRegistration} onGuestMode={handleGuestMode} />;
    }
  };

  return (
    <div className="App">
      {bootloaderVisible || !sessionReady ? <Bootloader /> : renderCurrentView()}
      <Toaster />
    </div>
  );
}

export default App;

