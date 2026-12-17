import React, { useState, useEffect, useCallback } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from './ui/card';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import UserAvatar from './UserAvatar';
import { Trophy, Medal, Award, ArrowLeft, Crown, Star, TrendingUp } from 'lucide-react';
import { authAPI } from '../services/api';

const PERIODS = [
  { id: 'current', label: 'Current' },
  { id: 'weekly', label: 'Weekly' },
  { id: 'monthly', label: 'Monthly' },
  { id: 'yearly', label: 'Yearly' },
];

const Leaderboard = ({ onBack, currentUser }) => {
  const [leaderboardData, setLeaderboardData] = useState([]);
  const [loading, setLoading] = useState(true);
  const [userPosition, setUserPosition] = useState(null);
  const [period, setPeriod] = useState('weekly');
  const [periodInfo, setPeriodInfo] = useState(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState('');

  const loadLeaderboardData = useCallback(async () => {
    try {
      setLoading(true);

      setError('');
      if (currentUser?.isGuest || !currentUser?.id) {
        setLeaderboardData([]);
        setUserPosition(null);
        setPeriodInfo(null);
        setTotal(0);
        setError('Sign in to view verified period rankings.');
        return;
      }
      if (period === 'current') {
        const [entries, rank] = await Promise.all([
          authAPI.getLeaderboard(100, 0),
          authAPI.getUserRank(currentUser.id),
        ]);
        setLeaderboardData((entries || []).map((entry) => ({ ...entry, is_current_user: entry.user_id === currentUser.id })));
        setUserPosition(rank?.rank ? { rank: rank.rank, cramcoins: currentUser.cramcoins } : null);
        setPeriodInfo(null);
        setTotal((entries || []).length);
      } else {
        const result = await authAPI.getPeriodLeaderboard(period, 100, 0);
        setLeaderboardData(result.items || []);
        setUserPosition(result.current_user_position || null);
        setPeriodInfo(result.period || null);
        setTotal(result.total || 0);
      }
    } catch (requestError) {
      setError(requestError.message || 'The leaderboard is temporarily unavailable.');
      setLeaderboardData([]);
      setUserPosition(null);
      setPeriodInfo(null);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, [currentUser?.id, currentUser?.cramcoins, currentUser?.isGuest, period]);

  useEffect(() => {
    loadLeaderboardData();
  }, [loadLeaderboardData]);

  const getLevelColor = (level) => {
    switch (level) {
      case 'Diamond': return 'bg-gradient-to-r from-blue-400 to-cyan-400';
      case 'Platinum': return 'bg-gradient-to-r from-gray-300 to-gray-400';
      case 'Gold': return 'bg-gradient-to-r from-yellow-400 to-amber-400';
      case 'Silver': return 'bg-gradient-to-r from-gray-400 to-gray-500';
      case 'Bronze': return 'bg-gradient-to-r from-amber-600 to-orange-600';
      default: return 'bg-gradient-to-r from-gray-500 to-gray-600';
    }
  };

  const getRankBadgeColor = (rank) => {
    if (rank <= 3) return 'bg-gradient-to-r from-yellow-400 to-orange-500 text-black';
    if (rank <= 10) return 'bg-gradient-to-r from-green-500 to-green-600 text-white';
    return 'bg-gray-600 text-white';
  };

  const getLevelIcon = (level, rank) => {
    if (rank <= 3) {
      return rank === 1 ? <Crown className="h-5 w-5 text-yellow-400" /> :
        rank === 2 ? <Medal className="h-5 w-5 text-gray-400" /> :
          <Award className="h-5 w-5 text-amber-600" />;
    }
    return <Star className="h-4 w-4 text-green-400" />;
  };

  const getIGN = (player) => player.username || player.in_game_name || player.inGameName || 'Unknown';
  const isCurrentUser = (player) => Boolean(player.is_current_user);

  if (loading) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-green-900 via-black to-green-800 text-white flex items-center justify-center">
        <div className="text-center">
          <div className="animate-spin rounded-full h-32 w-32 border-b-2 border-green-400 mx-auto mb-4"></div>
          <p className="text-xl">Loading leaderboard...</p>
        </div>
      </div>
    );
  }

  const hasTopThree = leaderboardData.length >= 3;

  return (
    <div className="min-h-screen bg-gradient-to-br from-green-900 via-black to-green-800 text-white" data-testid="leaderboard-page">
      <div className="container mx-auto p-6">
        <div className="flex items-center justify-between mb-8">
          <Button variant="ghost" onClick={onBack} className="text-white hover:bg-green-800/30" data-testid="leaderboard-back-btn">
            <ArrowLeft className="h-4 w-4 mr-2" /> Back to Dashboard
          </Button>
          <div className="text-center">
            <h1 className="text-3xl font-bold text-green-400 sm:text-4xl">Leaderboards</h1>
            <p className="mt-2 text-white/70">{period === 'current' ? 'Current standings update as spendable Cramcoins change.' : 'Final standings use spendable Cramcoins at period close. Names and avatars use current profiles.'}</p>
          </div>
          <div className="w-24"></div>
        </div>

        <div className="mb-5 flex flex-wrap justify-center gap-2" role="tablist" aria-label="Leaderboard period">
          {PERIODS.map((item) => <button key={item.id} type="button" role="tab" aria-selected={period === item.id} onClick={() => setPeriod(item.id)} className={`rounded-lg px-5 py-2.5 text-sm font-semibold ${period === item.id ? 'bg-green-500 text-slate-950' : 'border border-green-800/60 bg-black/30 text-green-100 hover:bg-green-900/40'}`}>{item.label}</button>)}
        </div>
        {error && <div role="alert" className="mx-auto mb-5 max-w-3xl rounded-xl border border-amber-700/50 bg-amber-950/30 p-4 text-center text-amber-100">{error}</div>}
        {periodInfo && <p className="mb-6 text-center text-sm text-white/60">Period closed {new Date(periodInfo.end).toLocaleString()} · Snapshot cutoff {new Date(periodInfo.cutoff_at).toLocaleString()}</p>}

        {hasTopThree && (
          <div className="mb-8">
            <div className="grid grid-cols-3 gap-4 max-w-4xl mx-auto">
              <div className="text-center mt-8">
                <Card className="bg-gradient-to-br from-gray-700 to-gray-900 border-gray-500/30 text-white">
                  <CardContent className="p-6">
                    <UserAvatar className="h-20 w-20 mx-auto mb-3" name={getIGN(leaderboardData[1])} profilePictureUrl={leaderboardData[1].profile_picture_url || leaderboardData[1].profilePictureUrl} fallbackClassName="bg-gradient-to-br from-gray-400 to-gray-600 text-white text-xl font-bold" />
                    <Medal className="h-6 w-6 text-gray-300 mx-auto mb-1" />
                    <h3 className="font-bold text-lg mb-1">{getIGN(leaderboardData[1])}</h3>
                    <p className="text-gray-300 text-sm">{leaderboardData[1].cramcoins?.toLocaleString()} coins</p>
                    <Badge className="mt-2 bg-slate-600 text-white">Final standing</Badge>
                  </CardContent>
                </Card>
              </div>

              <div className="text-center">
                <Card className="bg-gradient-to-br from-yellow-600 to-orange-700 border-yellow-400/30 text-black transform scale-105">
                  <CardContent className="p-6">
                    <UserAvatar className="h-24 w-24 mx-auto mb-3" name={getIGN(leaderboardData[0])} profilePictureUrl={leaderboardData[0].profile_picture_url || leaderboardData[0].profilePictureUrl} fallbackClassName="bg-gradient-to-br from-yellow-400 to-orange-500 text-black text-2xl font-bold" />
                    <Crown className="h-7 w-7 text-yellow-300 mx-auto mb-1" />
                    <h3 className="font-bold text-xl mb-1">{getIGN(leaderboardData[0])}</h3>
                    <p className="text-black/70 text-sm">{leaderboardData[0].cramcoins?.toLocaleString()} coins</p>
                    <Badge className="mt-2 bg-black text-yellow-400 font-semibold">Final standing</Badge>
                  </CardContent>
                </Card>
              </div>

              <div className="text-center mt-8">
                <Card className="bg-gradient-to-br from-amber-700 to-amber-900 border-amber-500/30 text-white">
                  <CardContent className="p-6">
                    <UserAvatar className="h-20 w-20 mx-auto mb-3" name={getIGN(leaderboardData[2])} profilePictureUrl={leaderboardData[2].profile_picture_url || leaderboardData[2].profilePictureUrl} fallbackClassName="bg-gradient-to-br from-amber-500 to-amber-700 text-white text-xl font-bold" />
                    <Award className="h-6 w-6 text-amber-300 mx-auto mb-1" />
                    <h3 className="font-bold text-lg mb-1">{getIGN(leaderboardData[2])}</h3>
                    <p className="text-amber-200 text-sm">{leaderboardData[2].cramcoins?.toLocaleString()} coins</p>
                    <Badge className="mt-2 bg-amber-800 text-white">Final standing</Badge>
                  </CardContent>
                </Card>
              </div>
            </div>
          </div>
        )}

        <Card className="bg-black/40 backdrop-blur-sm border-green-500/30">
          <CardHeader>
            <CardTitle className="flex items-center space-x-2 text-white">
              <Trophy className="h-5 w-5 text-green-400" />
              <span>Full Rankings</span>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="space-y-2">
              {leaderboardData.map((player) => (
                <div
                  key={getIGN(player) + player.rank}
                  data-testid={`leaderboard-row-${player.rank}`}
                  className={`flex items-center justify-between p-4 rounded-lg transition-all hover:bg-green-800/30 ${isCurrentUser(player) ? 'bg-green-600/20 border border-green-400/30' : 'bg-black/20'}`}
                >
                  <div className="flex items-center space-x-4">
                    <div className="flex items-center space-x-2">
                      <Badge className={`${getRankBadgeColor(player.rank)} font-bold min-w-[40px] justify-center`}>
                        #{player.rank}
                      </Badge>
                      {getLevelIcon(player.level, player.rank)}
                    </div>
                    <UserAvatar className="h-12 w-12" name={getIGN(player)} profilePictureUrl={player.profile_picture_url || player.profilePictureUrl} fallbackClassName={`${getLevelColor(player.level)} text-white font-semibold`} />
                    <div>
                      <div className="flex items-center space-x-2">
                        <h4 className="font-semibold text-lg text-white">{getIGN(player)}</h4>
                        {isCurrentUser(player) && (
                          <Badge variant="secondary" className="bg-green-600 text-white text-xs">You</Badge>
                        )}
                      </div>
                      <div className="text-sm text-white/60">Final rank for this period</div>
                    </div>
                  </div>
                  <div className="text-right">
                    <div className="flex items-center space-x-1 text-green-400 font-bold text-lg">
                      <span>{player.cramcoins?.toLocaleString()}</span>
                      <Trophy className="h-4 w-4" />
                    </div>
                    <p className="text-xs text-white/50">Cramcoins</p>
                  </div>
                </div>
              ))}

              {leaderboardData.length === 0 && (
                <div className="text-center py-8 text-white/60">
                  <Trophy className="h-12 w-12 mx-auto mb-3 opacity-50" />
                  <p>{error || (periodInfo ? 'No ranking entries were recorded for this period.' : 'No completed period snapshot is available yet.')}</p>
                </div>
              )}
            </div>
          </CardContent>
        </Card>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-6 mt-8">
          <Card className="bg-black/40 backdrop-blur-sm border-green-500/30">
            <CardContent className="p-6 text-center">
              <Trophy className="h-8 w-8 mx-auto mb-2 text-green-400" />
              <h3 className="font-semibold text-lg text-white">Your Rank</h3>
              <p className="text-3xl font-bold text-green-400" data-testid="user-rank">{userPosition ? `#${userPosition.rank}` : 'N/A'}</p>
              <p className="text-sm text-white/50">{userPosition ? `${userPosition.cramcoins?.toLocaleString() ?? '—'} Cramcoins${period === 'current' ? '' : ' at close'} · ` : ''}{period === 'current' ? `Visible top ${total}` : `Out of ${total} players`}</p>
            </CardContent>
          </Card>
          <Card className="bg-black/40 backdrop-blur-sm border-green-500/30">
            <CardContent className="p-6 text-center">
              <TrendingUp className="h-8 w-8 mx-auto mb-2 text-green-400" />
              <h3 className="font-semibold text-lg text-white">Your Cramcoins</h3>
              <p className="text-3xl font-bold text-green-400">{userPosition?.cramcoins?.toLocaleString() || '—'}</p>
              <p className="text-sm text-white/50">{period === 'current' ? 'Your current spendable balance' : 'Your spendable balance at the period close'}</p>
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
};

export default Leaderboard;
