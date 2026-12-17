import React from 'react';
import { Card, CardContent, CardHeader, CardTitle } from './ui/card';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { Progress } from './ui/progress';
import { resolveQuestionImageUrl } from '../services/api';
import { 
  Trophy, Star, Clock, Target, Home, RotateCcw, 
  TrendingUp, Award, Coins, CheckCircle, XCircle 
} from 'lucide-react';

const QuizResults = ({ results, onReturnHome, onRetryQuiz, onViewLeaderboard }) => {
  const score = results?.total_score ?? results?.score ?? 0;
  const totalQuestions = results?.total_questions ?? results?.totalQuestions ?? 0;
  const correctAnswers = results?.correct_answers ?? results?.correctAnswers ?? 0;
  const accuracy = results?.accuracy ?? 0;
  const answers = results?.answers || [];
  const incorrectAnswers = results?.incorrect_answers ?? answers.filter(answer => !(answer.is_correct ?? answer.correct) && (answer.selected_answer ?? answer.selectedAnswer) !== null).length;
  const unansweredQuestions = results?.unanswered_questions ?? answers.filter(answer => (answer.selected_answer ?? answer.selectedAnswer) === null).length;
  const totalPossibleScore = results?.total_possible_score;
  const totalTime = results?.total_time ?? results?.totalTime ?? 0;
  const formattedTime = `${Math.floor(totalTime / 60)}:${String(totalTime % 60).padStart(2, '0')}`;
  
  const performanceLevel = accuracy >= 80 ? 'Excellent' : 
                          accuracy >= 60 ? 'Good' : 
                          accuracy >= 40 ? 'Average' : 'Needs Improvement';
  
  const performanceColor = accuracy >= 80 ? 'text-green-400' : 
                          accuracy >= 60 ? 'text-blue-400' : 
                          accuracy >= 40 ? 'text-yellow-400' : 'text-red-400';

  const coinsEarned = results?.cramcoins_earned ?? score;
  const bonusCoins = results?.bonus_coins ?? (accuracy >= 80 ? Math.floor(score * 0.2) : 0);

  return (
    <div className="min-h-screen bg-gradient-to-br from-green-900 via-black to-green-800 text-white">
      <div className="container mx-auto p-6">
        <div className="text-center mb-8">
          <div className="text-6xl mb-4">
            {accuracy >= 80 ? '🎉' : accuracy >= 60 ? '👏' : accuracy >= 40 ? '👍' : '📚'}
          </div>
          <h1 className="text-4xl font-bold bg-gradient-to-r from-yellow-400 to-orange-500 bg-clip-text text-transparent mb-2">
            Quiz Complete!
          </h1>
          <p className="text-xl text-gray-300">
            {accuracy >= 80 ? 'Outstanding performance!' : 
             accuracy >= 60 ? 'Well done!' : 
             accuracy >= 40 ? 'Good effort!' : 'Keep practicing!'}
          </p>
        </div>

        <Card className="bg-white/10 backdrop-blur-sm border-white/20 max-w-4xl mx-auto mb-8">
          <CardContent className="p-8">
            <div className="text-center mb-8">
              <div className="inline-flex items-center justify-center w-32 h-32 bg-gradient-to-br from-yellow-400 to-orange-500 rounded-full mb-4">
                <span className="text-4xl font-bold text-black">{accuracy.toFixed(0)}%</span>
              </div>
              <h2 className={`text-2xl font-bold ${performanceColor} mb-2`}>{performanceLevel}</h2>
              <p className="text-gray-300">
                You got {correctAnswers} out of {totalQuestions} questions correct
              </p>
              <p className="text-sm text-gray-400 mt-1">
                {incorrectAnswers} incorrect · {unansweredQuestions} unanswered
                {totalPossibleScore !== undefined ? ` · ${score} of ${totalPossibleScore} possible points` : ''}
                {` · ${formattedTime} total time`}
              </p>
            </div>

            <div className="grid grid-cols-2 md:grid-cols-4 gap-6 mb-8">
              <div className="bg-white/5 rounded-lg p-6 text-center">
                <Trophy className="h-8 w-8 mx-auto mb-2 text-yellow-400" />
                <p className="text-2xl font-bold">{score}</p>
                <p className="text-sm text-gray-400">Total Score</p>
              </div>
              
              <div className="bg-white/5 rounded-lg p-6 text-center">
                <Target className="h-8 w-8 mx-auto mb-2 text-blue-400" />
                <p className="text-2xl font-bold">{correctAnswers}</p>
                <p className="text-sm text-gray-400">Correct</p>
              </div>
              
              <div className="bg-white/5 rounded-lg p-6 text-center">
                <Star className="h-8 w-8 mx-auto mb-2 text-green-400" />
                <p className="text-2xl font-bold">{accuracy.toFixed(1)}%</p>
                <p className="text-sm text-gray-400">Accuracy</p>
              </div>
              
              <div className="bg-white/5 rounded-lg p-6 text-center">
                <Coins className="h-8 w-8 mx-auto mb-2 text-yellow-400" />
                <p className="text-2xl font-bold">{coinsEarned + bonusCoins}</p>
                <p className="text-sm text-gray-400">Coins Earned</p>
              </div>
            </div>

            <Card className="bg-white/5 border-white/10 mb-8">
              <CardHeader>
                <CardTitle className="flex items-center space-x-2">
                  <Coins className="h-5 w-5 text-yellow-400" />
                  <span>Cramcoins Earned</span>
                </CardTitle>
              </CardHeader>
              <CardContent>
                <div className="space-y-3">
                  <div className="flex justify-between items-center">
                    <span>Base Score</span>
                    <span className="font-semibold">{coinsEarned} coins</span>
                  </div>
                  {bonusCoins > 0 && (
                    <div className="flex justify-between items-center">
                      <span className="flex items-center space-x-1">
                        <Award className="h-4 w-4 text-yellow-400" />
                        <span>High Accuracy Bonus (80%+)</span>
                      </span>
                      <span className="font-semibold text-green-400">+{bonusCoins} coins</span>
                    </div>
                  )}
                  <div className="border-t border-white/10 pt-3">
                    <div className="flex justify-between items-center text-lg font-bold">
                      <span>Total Earned</span>
                      <span className="text-yellow-400">{coinsEarned + bonusCoins} coins</span>
                    </div>
                  </div>
                </div>
              </CardContent>
            </Card>

            <div className="flex flex-col sm:flex-row gap-4 justify-center">
              <Button
                onClick={onReturnHome}
                className="bg-gradient-to-r from-blue-600 to-purple-600 hover:from-blue-700 hover:to-purple-700"
              >
                <Home className="h-4 w-4 mr-2" />
                Return to Dashboard
              </Button>
              
              <Button
                onClick={onRetryQuiz}
                variant="outline"
                className="border-white/30 hover:bg-white/10"
              >
                <RotateCcw className="h-4 w-4 mr-2" />
                Try Again
              </Button>
              
              <Button
                onClick={onViewLeaderboard}
                variant="outline"
                className="border-white/30 hover:bg-white/10"
              >
                <TrendingUp className="h-4 w-4 mr-2" />
                View Leaderboard
              </Button>
            </div>
          </CardContent>
        </Card>

        <Card className="bg-white/10 backdrop-blur-sm border-white/20 max-w-4xl mx-auto">
          <CardHeader>
            <CardTitle className="flex items-center space-x-2">
              <CheckCircle className="h-5 w-5 text-green-400" />
              <span>Question Review</span>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="space-y-4">
              {answers.map((answer, index) => {
                const question = answer.question && typeof answer.question === 'object' ? answer.question : answer;
                const isCorrect = answer.is_correct ?? answer.correct ?? false;
                const selectedAnswer = answer.selected_answer ?? answer.selectedAnswer ?? null;
                const correctAnswer = answer.correct_answer ?? question.correct_answer;
                const points = answer.points_earned ?? answer.points ?? 0;
                return (
                <div
                  key={answer.question_id || question.id || index}
                  className={`p-4 rounded-lg border ${
                    isCorrect
                      ? 'bg-green-600/10 border-green-500/30' 
                      : 'bg-red-600/10 border-red-500/30'
                  }`}
                >
                  <div className="flex items-start space-x-3">
                    <div className={`mt-1 ${isCorrect ? 'text-green-400' : 'text-red-400'}`}>
                      {isCorrect ? <CheckCircle className="h-5 w-5" /> : <XCircle className="h-5 w-5" />}
                    </div>
                    
                    <div className="flex-1">
                      <div className="flex items-center justify-between mb-2">
                        <h4 className="font-semibold">Question {index + 1}</h4>
                        <Badge variant={isCorrect ? "default" : "destructive"} className="text-xs">
                          {isCorrect ? `+${points} points` : '0 points'}
                        </Badge>
                      </div>
                      
                      <p className="text-sm text-gray-300 mb-3">
                        {question.question}
                      </p>
                      {answer.image_url && <img src={resolveQuestionImageUrl(answer.image_url)} alt="Question illustration" className="mb-3 max-h-48 rounded-lg" onError={(event) => { event.currentTarget.style.display = 'none'; }} />}
                      
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                        {question.options.map((option, optionIndex) => (
                          <div
                            key={optionIndex}
                            className={`p-2 rounded text-sm ${
                              optionIndex === correctAnswer
                                ? 'bg-green-600/20 border border-green-500/30 text-green-300'
                                : optionIndex === selectedAnswer && !isCorrect
                                ? 'bg-red-600/20 border border-red-500/30 text-red-300'
                                : 'bg-white/5 text-gray-400'
                            }`}
                          >
                            <span className="font-medium mr-2">
                              {String.fromCharCode(65 + optionIndex)}.
                            </span>
                            {option}
                            {optionIndex === correctAnswer && (
                              <CheckCircle className="h-3 w-3 inline ml-2" />
                            )}
                          </div>
                        ))}
                      </div>
                      {answer.explanation && <p className="text-sm text-gray-300 mt-3">{answer.explanation}</p>}
                    </div>
                  </div>
                </div>
              ); })}
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
};

export default QuizResults;
