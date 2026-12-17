import React, { useState, useEffect, useRef, useCallback } from 'react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from './ui/card';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { Progress } from './ui/progress';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from './ui/dialog';
import { Trophy, Users, Target, Clock, Play, Star, User, Lock, Coins, Calculator, FlaskConical, BookOpen, PenTool, Globe2, CheckCircle2, Loader2, Gift, RefreshCw, Download } from 'lucide-react';
import { quizAPI, authAPI } from '../services/api';
import {
  applyConfirmedChapterUnlock,
  isUnlockOutcomeUncertain,
  reconcileChapterUnlock,
} from '../services/chapterUnlock.mjs';
import { toast } from '../hooks/use-toast';

const Dashboard = ({ user, onStartQuiz, onViewLeaderboard, onViewProfile, onUpdateUser, onRefreshUserProfile }) => {
  const [subjects, setSubjects] = useState([]);
  const [dailyQuestData, setDailyQuestData] = useState(null);
  const [dailyQuestLoading, setDailyQuestLoading] = useState(false);
  const [dailyQuestError, setDailyQuestError] = useState(null);
  const [pendingClaims, setPendingClaims] = useState({});
  const pendingClaimsRef = useRef(new Set());
  const [loading, setLoading] = useState(true);
  const [unlockDialog, setUnlockDialog] = useState({ open: false, chapter: null });
  const [isUnlocking, setIsUnlocking] = useState(false);
  const unlockPendingRef = useRef(false);
  const [chapters, setChapters] = useState({});
  const [userRank, setUserRank] = useState(null);

  const loadDailyQuests = useCallback(async () => {
    if (user?.isGuest) {
      setDailyQuestData(null);
      setDailyQuestError(null);
      setDailyQuestLoading(false);
      return;
    }

    setDailyQuestLoading(true);
    setDailyQuestError(null);
    try {
      const response = await quizAPI.getDailyQuests();
      if (!response || !Array.isArray(response.quests)) {
        throw new Error('The daily quest response was incomplete.');
      }
      setDailyQuestData(response);
    } catch (error) {
      setDailyQuestData(null);
      setDailyQuestError(error.message || 'Daily quests could not be loaded.');
    } finally {
      setDailyQuestLoading(false);
    }
  }, [user?.isGuest]);

  const loadDashboardData = useCallback(async () => {
    try {
      setLoading(true);
      void loadDailyQuests();
      
      const subjectsData = await quizAPI.getSubjects();
      
      const chaptersData = {};
      for (const subject of subjectsData) {
        const subjectChapters = await quizAPI.getChapters(subject.id);
        chaptersData[subject.id] = subjectChapters;
      }
      
      setSubjects(subjectsData);
      setChapters(chaptersData);

      if (!user.isGuest && user.id) {
        try {
          const rankData = await authAPI.getUserRank(user.id);
          setUserRank(rankData.rank);
        } catch { /* ignore */ }
      }
      
    } catch (error) {
      console.error('Error loading dashboard data:', error);
      toast({
        title: "Error",
        description: "Failed to load dashboard data. Please refresh the page.",
        variant: "destructive"
      });
    } finally {
      setLoading(false);
    }
  }, [user?.id, user?.isGuest, loadDailyQuests]);

  useEffect(() => {
    loadDashboardData();
  }, [loadDashboardData]);

  const hasChapterAccess = (chapter) => (
    !chapter.is_locked || (user?.unlockedChapters || user?.unlocked_chapters || []).includes(chapter.id)
  );

  const syncAfterQuestClaim = async (claimResponse) => {
    if (claimResponse?.daily_quests && Array.isArray(claimResponse.daily_quests.quests)) {
      setDailyQuestData(claimResponse.daily_quests);
    }
    if (Number.isFinite(claimResponse?.balance)) {
      onUpdateUser?.({ ...user, cramcoins: claimResponse.balance });
    }

    const [profileResult, questsResult] = await Promise.allSettled([
      onRefreshUserProfile ? onRefreshUserProfile() : Promise.reject(new Error('Profile refresh is unavailable.')),
      quizAPI.getDailyQuests(),
    ]);
    if (questsResult.status === 'fulfilled' && Array.isArray(questsResult.value?.quests)) {
      setDailyQuestData(questsResult.value);
      setDailyQuestError(null);
    }
    return {
      profileRefreshed: profileResult.status === 'fulfilled',
      questsRefreshed: questsResult.status === 'fulfilled',
    };
  };

  const reconcileQuestState = async () => {
    const [profileResult, questsResult] = await Promise.allSettled([
      onRefreshUserProfile ? onRefreshUserProfile() : Promise.resolve(null),
      quizAPI.getDailyQuests(),
    ]);
    if (questsResult.status === 'fulfilled' && Array.isArray(questsResult.value?.quests)) {
      setDailyQuestData(questsResult.value);
      setDailyQuestError(null);
    }
    return profileResult.status === 'fulfilled';
  };

  const handleClaimQuest = async (quest) => {
    const pendingKey = `quest:${quest.id}`;
    if (pendingClaimsRef.current.size > 0) return;
    pendingClaimsRef.current.add(pendingKey);
    setPendingClaims((current) => ({ ...current, [pendingKey]: true }));

    try {
      const claimResponse = await quizAPI.claimDailyQuest(quest.id);
      if (!Number.isFinite(claimResponse?.balance)) {
        throw new Error('The server confirmed the request but returned no balance. Refresh to verify the claim.');
      }
      const sync = await syncAfterQuestClaim(claimResponse);
      const reward = claimResponse.quest?.reward_coins ?? quest.reward_coins;
      toast({
        title: 'Quest reward claimed',
        description: sync.profileRefreshed && sync.questsRefreshed
          ? `${reward} Cramcoins added. Your profile and daily quests are up to date.`
          : `${reward} Cramcoins claimed. The server confirmed the balance; some profile or quest details may need a refresh.`,
      });
    } catch (error) {
      await reconcileQuestState();
      toast({
        title: error.status === 409 ? 'Quest is not claimable' : 'Quest claim failed',
        description: error.message || 'The reward was not confirmed. Check your quest state and try again.',
        variant: 'destructive',
      });
    } finally {
      pendingClaimsRef.current.delete(pendingKey);
      setPendingClaims((current) => ({ ...current, [pendingKey]: false }));
    }
  };

  const handleClaimMilestone = async () => {
    const pendingKey = 'daily-bonus';
    if (pendingClaimsRef.current.size > 0) return;
    pendingClaimsRef.current.add(pendingKey);
    setPendingClaims((current) => ({ ...current, [pendingKey]: true }));

    try {
      const claimResponse = await quizAPI.claimDailyBonus();
      if (!Number.isFinite(claimResponse?.balance)) {
        throw new Error('The server confirmed the request but returned no balance. Refresh to verify the claim.');
      }
      const sync = await syncAfterQuestClaim(claimResponse);
      toast({
        title: 'Daily milestone claimed',
        description: sync.profileRefreshed && sync.questsRefreshed
          ? '100 Cramcoins added. Your profile and daily quests are up to date.'
          : '100 Cramcoins claimed. The server confirmed the balance; some profile or quest details may need a refresh.',
      });
    } catch (error) {
      await reconcileQuestState();
      toast({
        title: error.status === 409 ? 'Milestone is not claimable' : 'Milestone claim failed',
        description: error.message || 'The reward was not confirmed. Check your quest state and try again.',
        variant: 'destructive',
      });
    } finally {
      pendingClaimsRef.current.delete(pendingKey);
      setPendingClaims((current) => ({ ...current, [pendingKey]: false }));
    }
  };

  const handleChapterClick = async (subjectId, chapter) => {
    if (!hasChapterAccess(chapter) && !user.isGuest) {
      try {
        const accessData = await quizAPI.checkChapterAccess(chapter.id);
        if (!accessData.can_access) {
          setUnlockDialog({ open: true, chapter: chapter });
          return;
        }
        const unlockedChapters = user?.unlockedChapters || user?.unlocked_chapters || [];
        onUpdateUser?.({
          ...user,
          unlockedChapters: [...new Set([...unlockedChapters, chapter.id])],
        });
        try {
          await onRefreshUserProfile?.();
        } catch (refreshError) {
          console.error('Chapter access confirmed, but profile refresh failed:', refreshError);
        }
      } catch (error) {
        console.error('Error checking chapter access:', error);
        toast({
          title: "Access Check Failed",
          description: "Chapter access could not be verified. Please try again.",
          variant: "destructive"
        });
        return;
      }
    }
    
    if (!hasChapterAccess(chapter) && user.isGuest) {
      toast({
        title: "Chapter Locked",
        description: "Please create an account to unlock premium chapters!",
        variant: "destructive"
      });
      return;
    }
    
    onStartQuiz(subjectId, chapter.id);
  };

  const handleUnlockChapter = async () => {
    const chapter = unlockDialog.chapter;
    if (!chapter || unlockPendingRef.current) return;
    unlockPendingRef.current = true;
    setIsUnlocking(true);

    try {
      const unlockResponse = await quizAPI.unlockChapter(chapter.id);
      const result = await applyConfirmedChapterUnlock({
        user,
        response: unlockResponse,
        chapterId: chapter.id,
        updateUser: onUpdateUser,
        refreshProfile: onRefreshUserProfile,
      });
      setUnlockDialog({ open: false, chapter: null });

      toast({
        title: "Chapter Unlocked!",
        description: result.profileRefreshed
          ? `${chapter.name} has been unlocked successfully!`
          : `${chapter.name} has been unlocked. Your confirmed balance and access are shown; profile refresh failed.`,
      });
    } catch (error) {
      console.error('Error unlocking chapter:', error);
      if (isUnlockOutcomeUncertain(error)) {
        const reconciliation = await reconcileChapterUnlock(
          error,
          chapter.id,
          onRefreshUserProfile,
        );
        if (reconciliation.status === 'confirmed') {
          onUpdateUser?.(reconciliation.user);
          setUnlockDialog({ open: false, chapter: null });
          toast({
            title: "Chapter Unlocked!",
            description: `${chapter.name} is present in your refreshed profile. The purchase was confirmed.`,
          });
        } else {
          if (reconciliation.user) onUpdateUser?.(reconciliation.user);
          toast({
            title: "Purchase Status Unconfirmed",
            description: reconciliation.status === 'unconfirmed'
              ? "Your refreshed profile does not show this chapter as unlocked. The purchase request was not retried; please check your balance and access before trying again."
              : "The purchase may have completed, but your profile could not confirm it. Do not submit another purchase until access and balance can be checked.",
            variant: "destructive",
          });
        }
      } else {
        const insufficient = error.status === 400;
        if (insufficient) {
          try {
            await onRefreshUserProfile?.();
          } catch { /* Keep the server's definitive purchase rejection. */ }
        }
        toast({
          title: insufficient ? "Insufficient Cramcoins" : "Unlock Failed",
          description: error.message || (insufficient
            ? "There are not enough Cramcoins to unlock this chapter."
            : "The chapter could not be unlocked."),
          variant: "destructive"
        });
      }
    } finally {
      unlockPendingRef.current = false;
      setIsUnlocking(false);
    }
  };
  const getSubjectIcon = (iconName) => {
    const icons = {
      'calculator': Calculator,
      'flask-conical': FlaskConical,
      'book-open': BookOpen,
      'pen-tool': PenTool,
      'globe-2': Globe2,
    };
    const IconComponent = icons[iconName];
    return IconComponent ? <IconComponent className="h-6 w-6 text-white" /> : <span className="text-2xl">{iconName}</span>;
  };

  const getDifficultyColor = (difficulty) => {
    switch (difficulty) {
      case 'Easy': return 'bg-green-500';
      case 'Medium': return 'bg-yellow-500';
      case 'Hard': return 'bg-red-500';
      default: return 'bg-gray-500';
    }
  };

  const dailyQuests = dailyQuestData?.quests || [];
  const milestone = dailyQuestData?.milestone;
  const milestoneProgress = Math.max(0, Math.min(100, Number(milestone?.progress_percent) || 0));

  if (loading) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-green-900 via-black to-green-800 text-white flex items-center justify-center">
        <div className="text-center">
          <div className="animate-spin rounded-full h-32 w-32 border-b-2 border-green-400 mx-auto mb-4"></div>
          <p className="text-xl">Loading your dashboard...</p>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-green-900 via-black to-green-800 text-white">
      <div className="container mx-auto p-6">
        <div className="mb-8">
          <h1 className="text-4xl font-bold mb-2 text-white">
            Welcome{user.isGuest ? '' : ' back'}, <span className="text-green-400">{user.inGameName}</span>!
          </h1>
          <p className="text-white">Ready to {user.isGuest ? 'start' : 'continue'} your learning journey?</p>
          
          {user.isGuest && (
            <div className="mt-4 p-4 bg-orange-500/20 border border-orange-500/30 rounded-lg">
              <div className="flex items-center space-x-2">
                <User className="h-5 w-5 text-orange-400" />
                <p className="text-white font-medium">Playing in Guest Mode</p>
              </div>
              <p className="text-white/80 text-sm mt-1">
                Your progress won't be saved permanently. Create an account to save your achievements and compete on the leaderboard!
              </p>
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-4 gap-6 mb-8">
          <Card className="bg-gradient-to-br from-green-600 to-green-800 border-0 text-white" data-testid="stat-total-questions">
            <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
              <CardTitle className="text-sm font-medium">Total Questions</CardTitle>
              <Target className="h-4 w-4" />
            </CardHeader>
            <CardContent>
              <div className="text-2xl font-bold">{user.totalQuestions || 0}</div>
              <p className="text-xs text-white/60">Answered so far</p>
            </CardContent>
          </Card>

          <Card className="bg-gradient-to-br from-green-600 to-green-800 border-0 text-white" data-testid="stat-accuracy">
            <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
              <CardTitle className="text-sm font-medium">Accuracy</CardTitle>
              <Star className="h-4 w-4" />
            </CardHeader>
            <CardContent>
              <div className="text-2xl font-bold">{(user.accuracy || 0).toFixed(1)}%</div>
              <p className="text-xs text-white/60">{user.correctAnswers || 0} correct answers</p>
            </CardContent>
          </Card>

          <Card className="bg-gradient-to-br from-black to-green-900 border-0 text-white" data-testid="stat-study-time">
            <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
              <CardTitle className="text-sm font-medium">Study Time</CardTitle>
              <Clock className="h-4 w-4" />
            </CardHeader>
            <CardContent>
              <div className="text-2xl font-bold">{user.totalTime || '0m'}</div>
              <p className="text-xs text-white/60">Total time spent</p>
            </CardContent>
          </Card>

          <Card className="bg-gradient-to-br from-green-700 to-black border-0 text-white" data-testid="stat-rank">
            <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
              <CardTitle className="text-sm font-medium">Rank</CardTitle>
              <Trophy className="h-4 w-4" />
            </CardHeader>
            <CardContent>
              <div className="text-2xl font-bold">#{userRank || (user.isGuest ? '-' : '...')}</div>
              <Button 
                variant="ghost" 
                size="sm" 
                className="text-xs p-0 h-auto text-white hover:text-green-300"
                onClick={onViewLeaderboard}
              >
                View Leaderboard
              </Button>
            </CardContent>
          </Card>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <div className="lg:col-span-2">
            <Card className="bg-black/40 backdrop-blur-sm border-green-500/30">
              <CardHeader>
                <CardTitle className="text-white">Choose Your Subject</CardTitle>
                <CardDescription className="text-white">
                  Select a subject to start practicing
                </CardDescription>
              </CardHeader>
              <CardContent>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {subjects.map((subject) => (
                    <Card key={subject.id} className="bg-black/30 border-green-500/20 hover:bg-green-900/30 transition-all duration-200 cursor-pointer group">
                      <CardHeader className="pb-3">
                        <div className="flex items-center justify-between">
                          <div className="flex items-center space-x-3">
                            <div className={`w-12 h-12 rounded-xl ${subject.color} flex items-center justify-center group-hover:scale-110 transition-transform`}>
                              {getSubjectIcon(subject.icon)}
                            </div>
                            <div>
                              <CardTitle className="text-lg text-white">{subject.name}</CardTitle>
                              <p className="text-sm text-white">{chapters[subject.id]?.length || 0} chapters</p>
                            </div>
                          </div>
                        </div>
                      </CardHeader>
                      <CardContent className="pt-0">
                        <div className="space-y-2">
                          {(chapters[subject.id] || []).map((chapter) => (
                            <div key={chapter.id} className="flex items-center justify-between p-2 rounded-lg bg-black/20 hover:bg-green-800/30 transition-colors">
                              <div className="flex items-center space-x-2">
                                <span className="text-sm font-medium text-white">{chapter.name}</span>
                                <Badge variant="secondary" className={`text-xs ${getDifficultyColor(chapter.difficulty)} text-white`}>
                                  {chapter.difficulty}
                                </Badge>
                                {!hasChapterAccess(chapter) && (
                                  <div className="flex items-center space-x-1">
                                    <Lock className="h-3 w-3 text-yellow-400" />
                                    <span className="text-xs text-yellow-400">{chapter.unlock_cost}</span>
                                    <Coins className="h-3 w-3 text-yellow-400" />
                                  </div>
                                )}
                              </div>
                              <Button 
                                size="sm" 
                                variant="ghost"
                                onClick={() => handleChapterClick(subject.id, chapter)}
                                className="hover:bg-green-500/20 text-white"
                                disabled={!hasChapterAccess(chapter) && user.isGuest}
                              >
                                {!hasChapterAccess(chapter) ? (
                                  user.isGuest ? (
                                    <Lock className="h-4 w-4" />
                                  ) : (
                                    <>
                                      <Lock className="h-4 w-4 mr-1" />
                                      Unlock
                                    </>
                                  )
                                ) : (
                                  <>
                                    <Play className="h-4 w-4 mr-1" />
                                    Start
                                  </>
                                )}
                              </Button>
                            </div>
                          ))}
                        </div>
                      </CardContent>
                    </Card>
                  ))}
                </div>
              </CardContent>
            </Card>
          </div>

          <div className="space-y-6">
            <Card className="bg-black/40 backdrop-blur-sm border-green-500/30">
              <CardHeader>
                <CardTitle className="flex items-center space-x-2 text-white">
                  <Target className="h-5 w-5 text-green-400" />
                  <span>Daily Quests</span>
                </CardTitle>
                <CardDescription className="text-white">
                  Complete quests to earn extra Cramcoins
                </CardDescription>
              </CardHeader>
              <CardContent>
                {user?.isGuest ? (
                  <p className="text-sm text-white">Daily quests are available to registered users.</p>
                ) : dailyQuestLoading ? (
                  <div className="flex items-center gap-2 py-4 text-sm text-white" role="status">
                    <Loader2 className="h-4 w-4 animate-spin text-green-400" />
                    Loading your daily quests…
                  </div>
                ) : dailyQuestError ? (
                  <div className="space-y-3" role="alert">
                    <p className="text-sm text-red-300">{dailyQuestError}</p>
                    <Button size="sm" variant="outline" onClick={loadDailyQuests} className="border-green-500/40 text-white">
                      <RefreshCw className="h-4 w-4 mr-2" /> Retry
                    </Button>
                  </div>
                ) : dailyQuests.length === 0 ? (
                  <p className="text-sm text-white">No daily quests are available right now.</p>
                ) : (
                  <div className="space-y-4">
                    {dailyQuests.map((quest) => {
                      const current = Math.max(0, Number(quest.current_progress) || 0);
                      const target = Math.max(0, Number(quest.target_value) || 0);
                      const progress = target > 0 ? Math.min(100, (current / target) * 100) : 0;
                      const questStatus = quest.status || (quest.is_claimed ? 'claimed' : (quest.is_completed ? 'completed' : 'in_progress'));
                      const isClaiming = Boolean(pendingClaims[`quest:${quest.id}`]);
                      const badgeText = questStatus === 'claimed'
                        ? 'Claimed'
                        : (questStatus === 'completed'
                          ? (quest.can_claim ? 'Claim Available' : 'Completed')
                          : 'In Progress');

                      return (
                        <div key={quest.id} className="p-3 rounded-lg bg-black/30 border border-green-500/20">
                          <div className="flex items-start justify-between gap-3 mb-2">
                            <div>
                              <p className="text-sm font-medium text-white">{quest.title}</p>
                              <p className="text-xs text-white/80 mt-1">{quest.description}</p>
                            </div>
                            <Badge variant={questStatus === 'claimed' ? 'secondary' : (questStatus === 'completed' ? 'default' : 'outline')} className="shrink-0 text-xs">
                              {questStatus === 'claimed' && <CheckCircle2 className="h-3 w-3 mr-1" />}
                              {badgeText}
                            </Badge>
                          </div>
                          <Progress value={progress} className="h-2" />
                          <div className="flex items-center justify-between gap-2 mt-1 text-xs text-white">
                            <span>{current}/{target}</span>
                            <span className="inline-flex items-center gap-1 text-green-300">
                              <Coins className="h-3 w-3" /> {quest.reward_coins} Cramcoins
                            </span>
                          </div>
                          {questStatus === 'completed' && quest.can_claim && (
                            <Button
                              size="sm"
                              className="w-full mt-3 bg-green-600 hover:bg-green-700 text-white"
                              disabled={isClaiming || Object.values(pendingClaims).some(Boolean)}
                              onClick={() => handleClaimQuest(quest)}
                            >
                              {isClaiming ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <Gift className="h-4 w-4 mr-2" />}
                              {isClaiming ? 'Claiming…' : `Claim ${quest.reward_coins} Cramcoins`}
                            </Button>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </CardContent>
            </Card>

            {/* Separate daily completion milestone */}
            {!user?.isGuest && dailyQuestData?.milestone && (
              <Card className="bg-gradient-to-br from-green-900/70 via-black/70 to-black border-2 border-green-400/50 shadow-lg shadow-green-900/20">
                <CardHeader>
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <CardTitle className="flex items-center gap-2 text-white">
                        <Trophy className="h-5 w-5 text-yellow-300" /> Daily Completion Bonus
                      </CardTitle>
                      <CardDescription className="text-white mt-1">
                        Complete all four quests to unlock the separate bonus.
                      </CardDescription>
                    </div>
                    <Badge variant={milestone.is_claimed ? 'secondary' : (milestone.can_claim ? 'default' : 'outline')}>
                      {milestone.is_claimed ? 'Claimed' : (milestone.can_claim ? 'Ready to Claim' : 'In Progress')}
                    </Badge>
                  </div>
                </CardHeader>
                <CardContent className="space-y-3">
                  <div className="flex items-center justify-between text-sm text-white">
                    <span>{milestone.completed_count}/{milestone.total_quests} quests completed</span>
                    <span className="font-semibold text-green-300">{milestoneProgress}%</span>
                  </div>
                  <Progress value={milestoneProgress} className="h-3" />
                  <div className="grid grid-cols-5 text-[10px] text-white/80">
                    {[0, 25, 50, 75, 100].map((mark) => (
                      <span key={mark} className={`${mark <= milestoneProgress ? 'text-green-300 font-semibold' : ''} ${mark === 0 ? 'text-left' : (mark === 100 ? 'text-right' : 'text-center')}`}>
                        {mark}%
                      </span>
                    ))}
                  </div>
                  <div className="flex items-center justify-between border-t border-green-400/20 pt-3">
                    <span className="inline-flex items-center gap-2 text-sm font-semibold text-yellow-200">
                      <Coins className="h-4 w-4" /> {milestone.reward_coins} Cramcoins
                    </span>
                    {milestone.can_claim && !milestone.is_claimed && (
                      <Button
                        size="sm"
                        className="bg-yellow-400 hover:bg-yellow-300 text-black font-semibold"
                        disabled={Boolean(pendingClaims['daily-bonus']) || Object.values(pendingClaims).some(Boolean)}
                        onClick={handleClaimMilestone}
                      >
                        {pendingClaims['daily-bonus'] && <Loader2 className="h-4 w-4 mr-2 animate-spin" />}
                        {pendingClaims['daily-bonus'] ? 'Claiming…' : 'Claim 100 Cramcoins'}
                      </Button>
                    )}
                  </div>
                </CardContent>
              </Card>
            )}

            <Card className="bg-black/40 backdrop-blur-sm border-green-500/30">
              <CardHeader>
                <CardTitle className="text-white">Quick Actions</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <Button 
                  className="w-full bg-gradient-to-r from-green-600 to-green-700 hover:from-green-700 hover:to-green-800 text-white"
                  onClick={onViewLeaderboard}
                >
                  <Users className="h-4 w-4 mr-2" />
                  View Leaderboard
                </Button>
                <Button 
                  variant="outline" 
                  className="w-full border-green-500/30 hover:bg-green-800/30 text-white"
                  onClick={onViewProfile}
                >
                  <Trophy className="h-4 w-4 mr-2" />
                  My Profile
                </Button>
                <Button 
                  variant="outline" 
                  className="w-full border-green-500/30 hover:bg-green-800/30 text-white"
                  onClick={authAPI.downloadMobileApp}
                >
                  <Download className="h-4 w-4 mr-2" />
                  Download Mobile App
                </Button>
              </CardContent>
            </Card>
          </div>
        </div>

        <Dialog open={unlockDialog.open} onOpenChange={(open) => setUnlockDialog({ ...unlockDialog, open })}>
          <DialogContent className="bg-black/90 border-green-500/30 text-white">
            <DialogHeader>
              <DialogTitle className="flex items-center space-x-2 text-green-400">
                <Lock className="h-5 w-5" />
                <span>Unlock Chapter</span>
              </DialogTitle>
              <DialogDescription className="text-white">
                {unlockDialog.chapter && (
                  <>
                    Unlock <strong>{unlockDialog.chapter.name}</strong> to access premium content and advanced questions.
                  </>
                )}
              </DialogDescription>
            </DialogHeader>
            {unlockDialog.chapter && (
              <div className="space-y-4">
                <div className="bg-green-900/20 p-4 rounded-lg border border-green-500/30">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-sm text-white">Unlock Cost:</span>
                    <div className="flex items-center space-x-1">
                      <span className="font-bold text-green-400">{unlockDialog.chapter.unlock_cost}</span>
                      <Coins className="h-4 w-4 text-green-400" />
                    </div>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-sm text-white">Your Balance:</span>
                    <div className="flex items-center space-x-1">
                      <span className={`font-bold ${user.cramcoins >= unlockDialog.chapter.unlock_cost ? 'text-green-400' : 'text-red-400'}`}>
                        {user.cramcoins}
                      </span>
                      <Coins className="h-4 w-4 text-green-400" />
                    </div>
                  </div>
                </div>
                
                <div className="flex space-x-3">
                  <Button
                    variant="outline"
                    onClick={() => setUnlockDialog({ open: false, chapter: null })}
                    className="flex-1 border-green-500/30 hover:bg-green-800/30 text-white"
                  >
                    Cancel
                  </Button>
                  <Button
                    onClick={handleUnlockChapter}
                    disabled={isUnlocking}
                    className="flex-1 bg-gradient-to-r from-green-500 to-green-600 hover:from-green-600 hover:to-green-700 text-black font-semibold"
                  >
                    {isUnlocking ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <Lock className="h-4 w-4 mr-2" />}
                    {isUnlocking ? 'Unlocking…' : 'Unlock Now'}
                  </Button>
                </div>
              </div>
            )}
          </DialogContent>
        </Dialog>
      </div>
    </div>
  );
};

export default Dashboard;
