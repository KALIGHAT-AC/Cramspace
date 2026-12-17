import React, { useState, useEffect } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from './ui/card';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import UserAvatar from './UserAvatar';
import { Progress } from './ui/progress';
import { Tabs, TabsContent, TabsList, TabsTrigger } from './ui/tabs';
import {
  ArrowLeft, Trophy, Target, Clock, Star, TrendingUp,
  Calendar, Award, Flame, BookOpen, CheckCircle, Lock,
  Mail, MessageSquare
} from 'lucide-react';
import { authAPI } from '../services/api';

const LEVEL_THRESHOLDS = [
  { level: 'Novice', min: 0, max: 999 },
  { level: 'Bronze', min: 1000, max: 2499 },
  { level: 'Silver', min: 2500, max: 4999 },
  { level: 'Gold', min: 5000, max: 9999 },
  { level: 'Platinum', min: 10000, max: 19999 },
  { level: 'Diamond', min: 20000, max: Infinity },
];

const AVAILABLE_ACHIEVEMENTS = [
  { id: 'first_100', name: 'Century Club', description: 'Answer 100 questions correctly' },
  { id: 'week_streak', name: 'Week Warrior', description: 'Maintain 7-day streak' },
  { id: 'math_master', name: 'Math Master', description: 'Complete all Math chapters' },
  { id: 'speed_demon', name: 'Speed Demon', description: 'Answer 10 questions in under 2 minutes' },
];

const Profile = ({ user, onBack, onContactUs }) => {
  const [selectedTab, setSelectedTab] = useState('overview');
  const [profileData, setProfileData] = useState(null);
  const [userRank, setUserRank] = useState(null);

  useEffect(() => {
    if (user && !user.isGuest) {
      authAPI.getProfile().then(data => {
        setProfileData({
          ...user,
          inGameName: data.in_game_name || data.inGameName || user.inGameName,
          email: data.email || user.email,
          profilePictureUrl: data.profile_picture_url || data.profilePictureUrl || user.profilePictureUrl,
          cramcoins: data.cramcoins ?? user.cramcoins,
          level: data.level || user.level,
          levelProgressionPoints: data.level_progression_points ?? data.levelProgressionPoints ?? user.levelProgressionPoints ?? 0,
          levelBaseline: data.level_baseline || data.levelBaseline || user.levelBaseline || data.level || user.level,
          levelBaselinePoints: data.level_baseline_points ?? data.levelBaselinePoints ?? user.levelBaselinePoints ?? 0,
          totalQuestions: data.total_questions ?? data.totalQuestions ?? user.totalQuestions,
          correctAnswers: data.correct_answers ?? data.correctAnswers ?? user.correctAnswers,
          accuracy: data.accuracy ?? user.accuracy,
          streak: data.streak ?? user.streak,
          bestStreak: data.best_streak ?? data.bestStreak ?? user.bestStreak,
          totalTime: data.total_time || data.totalTime || user.totalTime,
          joinDate: data.join_date || data.joinDate || user.joinDate,
          achievements: data.achievements || user.achievements || [],
        });
      }).catch(() => setProfileData(user));

      if (user.id) {
        authAPI.getUserRank(user.id).then(r => setUserRank(r.rank)).catch(() => {});
      }
    }
  }, [user]);

  const p = profileData || user;
  if (!p) return null;

  const currentThreshold = LEVEL_THRESHOLDS.find(t => t.level === p.level) || LEVEL_THRESHOLDS[0];
  const currentRank = LEVEL_THRESHOLDS.indexOf(currentThreshold);
  const nextThreshold = LEVEL_THRESHOLDS[currentRank + 1];
  const baselineRank = Math.max(currentRank, LEVEL_THRESHOLDS.findIndex(t => t.level === p.levelBaseline));
  const progressionPoints = Number.isSafeInteger(p.levelProgressionPoints) ? p.levelProgressionPoints : 0;
  const baselinePoints = Number.isSafeInteger(p.levelBaselinePoints) ? p.levelBaselinePoints : progressionPoints;
  const earnedSinceBaseline = Math.max(0, progressionPoints - baselinePoints);
  const earnedWithinCurrentLevel = Math.max(0, earnedSinceBaseline - (currentThreshold.min - LEVEL_THRESHOLDS[baselineRank].min));
  const pointsToNext = nextThreshold ? Math.max(0, nextThreshold.min - currentThreshold.min - earnedWithinCurrentLevel) : 0;
  const levelProgress = nextThreshold
    ? Math.min(100, (earnedWithinCurrentLevel / (nextThreshold.min - currentThreshold.min)) * 100)
    : 100;

  const mergedAchievements = AVAILABLE_ACHIEVEMENTS.map(a => {
    const userAch = (p.achievements || []).find(ua => ua.id === a.id);
    return { ...a, unlocked: userAch?.unlocked || false, unlock_date: userAch?.unlock_date };
  });

  const getAchievementIcon = (ach) => {
    const icons = { 'first_100': Target, 'week_streak': Flame, 'math_master': BookOpen, 'speed_demon': TrendingUp };
    const Icon = icons[ach.id] || Award;
    return <Icon className="h-6 w-6" />;
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-green-900 via-black to-green-800 text-white" data-testid="profile-page">
      <div className="container mx-auto p-6">
        <div className="flex items-center justify-between mb-8">
          <Button variant="ghost" onClick={onBack} className="text-white hover:bg-green-800/30" data-testid="profile-back-btn">
            <ArrowLeft className="h-4 w-4 mr-2" /> Back to Dashboard
          </Button>
          <h1 className="text-3xl font-bold text-green-400">Player Profile</h1>
          <Button variant="outline" onClick={onContactUs} className="border-green-500/30 text-white hover:bg-green-800/30" data-testid="profile-contact-btn">
            <MessageSquare className="h-4 w-4 mr-2" /> Contact Us
          </Button>
        </div>

        <Card className="bg-black/40 backdrop-blur-sm border-green-500/30 mb-8">
          <CardContent className="p-8">
            <div className="flex flex-col md:flex-row items-center md:items-start space-y-6 md:space-y-0 md:space-x-8">
              <div className="text-center md:text-left">
                <UserAvatar className="h-32 w-32 mx-auto md:mx-0 mb-4" name={p.inGameName} profilePictureUrl={p.profilePictureUrl || p.profile_picture_url} fallbackClassName="bg-gradient-to-br from-green-500 to-green-700 text-white text-4xl font-bold" />
                <h2 className="text-3xl font-bold mb-2 text-white" data-testid="profile-ign">{p.inGameName}</h2>
                <div className="flex items-center justify-center md:justify-start space-x-2 mb-4">
                  <Badge className="bg-gradient-to-r from-green-500 to-green-600 text-black font-semibold">
                    <Trophy className="h-4 w-4 mr-1" /> {p.level}
                  </Badge>
                  {p.joinDate && (
                    <Badge variant="outline" className="border-green-500/30 text-white/70">
                      <Calendar className="h-4 w-4 mr-1" /> Joined {new Date(p.joinDate).toLocaleDateString()}
                    </Badge>
                  )}
                  {userRank && (
                    <Badge variant="outline" className="border-green-500/30 text-green-400">
                      Rank #{userRank}
                    </Badge>
                  )}
                </div>

                {nextThreshold && (
                  <div className="bg-black/30 rounded-lg p-4 max-w-md border border-green-500/20">
                    <div className="flex justify-between items-center mb-2">
                      <span className="text-sm font-medium text-white">Progress to {nextThreshold.level}</span>
                      <span className="text-sm text-green-400">{levelProgress.toFixed(0)}%</span>
                    </div>
                    <Progress value={levelProgress} className="h-2 mb-2" />
                    <p className="text-xs text-white/50">{pointsToNext.toLocaleString()} progression points needed</p>
                  </div>
                )}
              </div>

              <div className="grid grid-cols-2 gap-6 flex-1">
                <div className="bg-black/30 rounded-lg p-6 text-center border border-green-500/20">
                  <Trophy className="h-8 w-8 mx-auto mb-2 text-green-400" />
                  <p className="text-2xl font-bold text-green-400" data-testid="profile-coins">{(p.cramcoins || 0).toLocaleString()}</p>
                  <p className="text-sm text-white/50">Cramcoins</p>
                </div>
                <div className="bg-black/30 rounded-lg p-6 text-center border border-green-500/20">
                  <Target className="h-8 w-8 mx-auto mb-2 text-green-400" />
                  <p className="text-2xl font-bold text-white" data-testid="profile-questions">{p.totalQuestions || 0}</p>
                  <p className="text-sm text-white/50">Questions Answered</p>
                </div>
                <div className="bg-black/30 rounded-lg p-6 text-center border border-green-500/20">
                  <Star className="h-8 w-8 mx-auto mb-2 text-green-400" />
                  <p className="text-2xl font-bold text-white" data-testid="profile-accuracy">{(p.accuracy || 0).toFixed(1)}%</p>
                  <p className="text-sm text-white/50">Accuracy Rate</p>
                </div>
                <div className="bg-black/30 rounded-lg p-6 text-center border border-green-500/20">
                  <Flame className="h-8 w-8 mx-auto mb-2 text-green-400" />
                  <p className="text-2xl font-bold text-white" data-testid="profile-streak">{p.streak || 0}</p>
                  <p className="text-sm text-white/50">Quiz Streak</p>
                </div>
              </div>
            </div>
          </CardContent>
        </Card>

        <Tabs value={selectedTab} onValueChange={setSelectedTab}>
          <TabsList className="grid w-full grid-cols-3 mb-8 bg-black/40">
            <TabsTrigger value="overview" data-testid="tab-overview">Overview</TabsTrigger>
            <TabsTrigger value="achievements" data-testid="tab-achievements">Achievements</TabsTrigger>
            <TabsTrigger value="statistics" data-testid="tab-statistics">Statistics</TabsTrigger>
          </TabsList>

          <TabsContent value="overview">
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <Card className="bg-black/40 backdrop-blur-sm border-green-500/30">
                <CardHeader>
                  <CardTitle className="flex items-center space-x-2 text-white">
                    <TrendingUp className="h-5 w-5 text-green-400" />
                    <span>Quick Stats</span>
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="flex items-center justify-between p-3 bg-black/30 rounded-lg border border-green-500/10">
                    <span className="text-white/70">Total Score</span>
                    <span className="font-bold text-green-400">{(p.cramcoins || 0).toLocaleString()} coins</span>
                  </div>
                  <div className="flex items-center justify-between p-3 bg-black/30 rounded-lg border border-green-500/10">
                    <span className="text-white/70">Questions Answered</span>
                    <span className="font-bold text-white">{p.totalQuestions || 0}</span>
                  </div>
                  <div className="flex items-center justify-between p-3 bg-black/30 rounded-lg border border-green-500/10">
                    <span className="text-white/70">Correct Answers</span>
                    <span className="font-bold text-green-400">{p.correctAnswers || 0}</span>
                  </div>
                  <div className="flex items-center justify-between p-3 bg-black/30 rounded-lg border border-green-500/10">
                    <span className="text-white/70">Best Streak</span>
                    <span className="font-bold text-white">{p.bestStreak || p.streak || 0}</span>
                  </div>
                  <div className="flex items-center justify-between p-3 bg-black/30 rounded-lg border border-green-500/10">
                    <span className="text-white/70">Study Time</span>
                    <span className="font-bold text-white">{p.totalTime || '0m'}</span>
                  </div>
                </CardContent>
              </Card>

              <Card className="bg-black/40 backdrop-blur-sm border-green-500/30">
                <CardHeader>
                  <CardTitle className="flex items-center space-x-2 text-white">
                    <Mail className="h-5 w-5 text-green-400" />
                    <span>Account Information</span>
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="p-4 bg-black/30 rounded-lg border border-green-500/10">
                    <p className="text-sm text-white/50 mb-1">In Game Name</p>
                    <p className="font-semibold text-white">{p.inGameName}</p>
                  </div>
                  <div className="p-4 bg-black/30 rounded-lg border border-green-500/10">
                    <p className="text-sm text-white/50 mb-1">Email Address</p>
                    <p className="font-semibold text-white">{p.email}</p>
                  </div>
                  <div className="p-4 bg-black/30 rounded-lg border border-green-500/10">
                    <p className="text-sm text-white/50 mb-1">Member Since</p>
                    <p className="font-semibold text-white">
                      {p.joinDate ? new Date(p.joinDate).toLocaleDateString('en-US', { year: 'numeric', month: 'long', day: 'numeric' }) : 'N/A'}
                    </p>
                  </div>
                  <div className="p-4 bg-black/30 rounded-lg border border-green-500/10">
                    <p className="text-sm text-white/50 mb-1">Current Level</p>
                    <p className="font-semibold text-green-400">{p.level}</p>
                  </div>
                  {p.isGuest && (
                    <div className="p-4 bg-orange-500/10 rounded-lg border border-orange-500/30">
                      <p className="text-sm text-orange-300 font-medium">Guest accounts don't save progress. Create an account to keep your stats!</p>
                    </div>
                  )}
                </CardContent>
              </Card>
            </div>
          </TabsContent>

          <TabsContent value="achievements">
            <Card className="bg-black/40 backdrop-blur-sm border-green-500/30">
              <CardHeader>
                <CardTitle className="flex items-center space-x-2 text-white">
                  <Award className="h-5 w-5 text-green-400" />
                  <span>Achievements ({mergedAchievements.filter(a => a.unlocked).length}/{mergedAchievements.length})</span>
                </CardTitle>
              </CardHeader>
              <CardContent>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {mergedAchievements.map((ach) => (
                    <div
                      key={ach.id}
                      data-testid={`achievement-${ach.id}`}
                      className={`p-6 rounded-lg border transition-all ${ach.unlocked
                        ? 'bg-green-600/10 border-green-400/30'
                        : 'bg-black/30 border-green-500/10 opacity-60'
                      }`}
                    >
                      <div className="flex items-start space-x-4">
                        <div className={`p-3 rounded-lg ${ach.unlocked ? 'bg-green-500/20 text-green-400' : 'bg-gray-600/20 text-gray-400'}`}>
                          {ach.unlocked ? getAchievementIcon(ach) : <Lock className="h-6 w-6" />}
                        </div>
                        <div className="flex-1">
                          <div className="flex items-center space-x-2 mb-2">
                            <h4 className="font-semibold text-white">{ach.name}</h4>
                            {ach.unlocked && (
                              <Badge className="bg-green-600 text-white text-xs">
                                <CheckCircle className="h-3 w-3 mr-1" /> Unlocked
                              </Badge>
                            )}
                          </div>
                          <p className="text-sm text-white/50">{ach.description}</p>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value="statistics">
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <Card className="bg-black/40 backdrop-blur-sm border-green-500/30">
                <CardHeader>
                  <CardTitle className="flex items-center space-x-2 text-white">
                    <TrendingUp className="h-5 w-5 text-green-400" />
                    <span>Performance</span>
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-6">
                  <div className="grid grid-cols-2 gap-4">
                    <div className="text-center p-4 bg-black/30 rounded-lg border border-green-500/10">
                      <p className="text-2xl font-bold text-green-400">{p.correctAnswers || 0}</p>
                      <p className="text-sm text-white/50">Correct Answers</p>
                    </div>
                    <div className="text-center p-4 bg-black/30 rounded-lg border border-green-500/10">
                      <p className="text-2xl font-bold text-red-400">{Math.max(0, (p.totalQuestions || 0) - (p.correctAnswers || 0))}</p>
                      <p className="text-sm text-white/50">Wrong Answers</p>
                    </div>
                  </div>
                  <div className="text-center p-4 bg-black/30 rounded-lg border border-green-500/10">
                    <p className="text-3xl font-bold text-green-400">{p.totalTime || '0m'}</p>
                    <p className="text-sm text-white/50">Total Study Time</p>
                  </div>
                  <div className="text-center p-4 bg-black/30 rounded-lg border border-green-500/10">
                    <p className="text-3xl font-bold text-green-400">{(p.accuracy || 0).toFixed(1)}%</p>
                    <p className="text-sm text-white/50">Overall Accuracy</p>
                  </div>
                </CardContent>
              </Card>

              <Card className="bg-black/40 backdrop-blur-sm border-green-500/30">
                <CardHeader>
                  <CardTitle className="flex items-center space-x-2 text-white">
                    <Flame className="h-5 w-5 text-green-400" />
                    <span>Streaks & Milestones</span>
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="p-4 bg-black/30 rounded-lg border border-green-500/10">
                    <div className="flex justify-between items-center">
                      <span className="text-white/70">Current Streak</span>
                      <span className="text-2xl font-bold text-green-400">{p.streak || 0}</span>
                    </div>
                  </div>
                  <div className="p-4 bg-black/30 rounded-lg border border-green-500/10">
                    <div className="flex justify-between items-center">
                      <span className="text-white/70">Best Streak</span>
                      <span className="text-2xl font-bold text-white">{p.bestStreak || p.streak || 0}</span>
                    </div>
                  </div>
                  <div className="p-4 bg-black/30 rounded-lg border border-green-500/10">
                    <div className="flex justify-between items-center">
                      <span className="text-white/70">Achievements Unlocked</span>
                      <span className="text-2xl font-bold text-green-400">{mergedAchievements.filter(a => a.unlocked).length}/{mergedAchievements.length}</span>
                    </div>
                  </div>
                  <div className="p-4 bg-black/30 rounded-lg border border-green-500/10">
                    <div className="flex justify-between items-center">
                      <span className="text-white/70">Global Rank</span>
                      <span className="text-2xl font-bold text-green-400">#{userRank || 'N/A'}</span>
                    </div>
                  </div>
                </CardContent>
              </Card>
            </div>
          </TabsContent>
        </Tabs>
      </div>
    </div>
  );
};

export default Profile;
