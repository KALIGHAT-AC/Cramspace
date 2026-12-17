import React, { useState, useEffect } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from './ui/card';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { Progress } from './ui/progress';
import { Clock, Trophy, ArrowLeft, CheckCircle, XCircle } from 'lucide-react';
import { quizAPI, resolveQuestionImageUrl } from '../services/api';
import { toast } from '../hooks/use-toast';

const QuizInterface = ({ subjectId, chapterId, onExit, onComplete, user }) => {
  const [currentQuestionIndex, setCurrentQuestionIndex] = useState(0);
  const [selectedAnswer, setSelectedAnswer] = useState(null);
  const [timeRemaining, setTimeRemaining] = useState(30);
  const [score, setScore] = useState(0);
  const [answeredQuestions, setAnsweredQuestions] = useState([]);
  const [showResult, setShowResult] = useState(false);
  const [isAnswered, setIsAnswered] = useState(false);
  const [questions, setQuestions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [quizAttemptId, setQuizAttemptId] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const currentQuestion = questions[currentQuestionIndex];

  useEffect(() => {
    loadQuizQuestions();
  }, [subjectId, chapterId]);

  const loadQuizQuestions = async () => {
    try {
      setLoading(true);
      
      if (user.isGuest) {
        const mockQuestions = [
          { id: 'q1', question: 'What is 2 + 2?', options: ['2', '3', '4', '5'], correct_answer: 2, points: 10, time_limit: 30, difficulty: 'Easy' },
          { id: 'q2', question: 'What is the capital of France?', options: ['London', 'Berlin', 'Paris', 'Madrid'], correct_answer: 2, points: 10, time_limit: 30, difficulty: 'Easy' },
          { id: 'q3', question: 'Which planet is closest to the Sun?', options: ['Venus', 'Mercury', 'Earth', 'Mars'], correct_answer: 1, points: 10, time_limit: 30, difficulty: 'Easy' },
        ];
        setQuestions(mockQuestions);
      } else {
        const quizData = await quizAPI.getQuestions(subjectId, chapterId, 10);
        setQuestions(quizData.questions || []);
        setQuizAttemptId(quizData.attempt_id);
      }
    } catch (error) {
      console.error('Error loading quiz questions:', error);
      toast({
        title: "Error",
        description: "Failed to load quiz questions. Please try again.",
        variant: "destructive"
      });
      onExit();
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (currentQuestion && timeRemaining > 0 && !isAnswered) {
      const timer = setTimeout(() => {
        setTimeRemaining(timeRemaining - 1);
      }, 1000);
      return () => clearTimeout(timer);
    } else if (timeRemaining === 0 && !isAnswered) {
      handleTimeUp();
    }
  }, [timeRemaining, isAnswered, currentQuestion]);

  useEffect(() => {
    if (currentQuestion) {
      setTimeRemaining(currentQuestion.time_limit);
      setSelectedAnswer(null);
      setIsAnswered(false);
      setShowResult(false);
    }
  }, [currentQuestionIndex, currentQuestion]);

  const handleTimeUp = () => {
    setIsAnswered(true);
    setShowResult(Boolean(user.isGuest));
    setAnsweredQuestions(prev => [...prev, {
      question: currentQuestion,
      questionId: currentQuestion.id,
      selectedAnswer: null,
      correct: false,
      points: 0,
      timeSpent: currentQuestion.time_limit
    }]);
  };

  const handleAnswerSelect = (answerIndex) => {
    if (isAnswered) return;
    
    setSelectedAnswer(answerIndex);
    setIsAnswered(true);
    setShowResult(Boolean(user.isGuest));

    // Only guest mock questions are graded in the browser. Registered answers
    // are evaluated by the backend after the attempt is submitted.
    const isCorrect = user.isGuest && answerIndex === currentQuestion.correct_answer;
    const pointsEarned = isCorrect ? currentQuestion.points : 0;
    
    if (isCorrect) {
      setScore(score + pointsEarned);
    }
    
    setAnsweredQuestions(prev => [...prev, {
      question: currentQuestion,
      questionId: currentQuestion.id,
      selectedAnswer: answerIndex,
      correct: isCorrect,
      points: pointsEarned,
      timeSpent: currentQuestion.time_limit - timeRemaining
    }]);
  };

  const handleNextQuestion = () => {
    if (currentQuestionIndex < questions.length - 1) {
      setCurrentQuestionIndex(currentQuestionIndex + 1);
    } else {
      handleQuizComplete();
    }
  };

  const handleQuizComplete = async () => {
    if (user.isGuest) {
      // For guests, just show results without backend submission
      const totalQuestions = questions.length;
      const correctAnswers = answeredQuestions.filter(q => q.correct).length;
      const accuracy = (correctAnswers / totalQuestions) * 100;
      
      onComplete({
        score,
        totalQuestions,
        correctAnswers,
        accuracy,
        answers: answeredQuestions
      });
      return;
    }

    if (!quizAttemptId || isSubmitting) return;
    try {
      setIsSubmitting(true);
      const recordedAnswers = new Map(answeredQuestions.map(answer => [answer.questionId, answer]));
      const answers = questions.map(question => {
        const answer = recordedAnswers.get(question.id);
        return {
          question_id: question.id,
          selected_answer: answer ? answer.selectedAnswer : null,
          time_spent: answer ? answer.timeSpent : 0
        };
      });

      const totalTime = answers.reduce((total, answer) => total + answer.time_spent, 0);

      const result = await quizAPI.submitQuiz(quizAttemptId, answers, totalTime);
      onComplete(result);
    } catch (error) {
      console.error('Error submitting quiz:', error);
      toast({
        title: "Error",
        description: "Failed to submit quiz. Please try again.",
        variant: "destructive"
      });
    } finally {
      setIsSubmitting(false);
    }
  };

  const getAnswerButtonClass = (index) => {
    if (!showResult) {
      return selectedAnswer === index 
        ? "bg-green-600 hover:bg-green-700 text-white border-green-500"
        : "bg-black/30 hover:bg-green-800/30 text-white border-green-500/30";
    }
    
    if (user.isGuest && index === currentQuestion.correct_answer) {
      return "bg-green-600 text-white border-green-500";
    }
    
    if (user.isGuest && index === selectedAnswer && index !== currentQuestion.correct_answer) {
      return "bg-red-600 text-white border-red-500";
    }
    
    return "bg-black/30 text-white border-green-500/30";
  };

  if (loading) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-green-900 via-black to-green-800 text-white flex items-center justify-center">
        <div className="text-center">
          <div className="animate-spin rounded-full h-32 w-32 border-b-2 border-green-400 mx-auto mb-4"></div>
          <p className="text-xl">Loading quiz questions...</p>
        </div>
      </div>
    );
  }

  if (!currentQuestion) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-slate-900 via-purple-900 to-slate-900 flex items-center justify-center">
        <Card className="bg-black/40 backdrop-blur-sm border-green-500/30 text-white">
          <CardContent className="p-8 text-center">
            <h3 className="text-xl font-semibold mb-4 text-white">No Questions Available</h3>
            <p className="text-white mb-6">Sorry, there are no questions for this chapter yet.</p>
            <Button onClick={onExit} className="bg-gradient-to-r from-green-500 to-green-600 hover:from-green-600 hover:to-green-700 text-black">
              <ArrowLeft className="h-4 w-4 mr-2" />
              Back to Dashboard
            </Button>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-green-900 via-black to-green-800 text-white">
      <div className="container mx-auto p-6">
        <div className="flex items-center justify-between mb-6">
          <Button
            variant="ghost"
            onClick={onExit}
            className="text-white hover:bg-green-800/30"
          >
            <ArrowLeft className="h-4 w-4 mr-2" />
            Exit Quiz
          </Button>
          
          <div className="flex items-center space-x-4">
            <Badge variant="secondary" className="bg-yellow-500 text-black">
              Question {currentQuestionIndex + 1} of {questions.length}
            </Badge>
            <div className="flex items-center space-x-2 bg-black/40 rounded-lg px-3 py-1">
              <Trophy className="h-4 w-4 text-green-400" />
              <span className="text-white">{score} points</span>
            </div>
          </div>
        </div>

        <div className="mb-6">
          <Progress 
            value={(currentQuestionIndex / questions.length) * 100} 
            className="h-2"
          />
        </div>

        <Card className="bg-black/40 backdrop-blur-sm border-green-500/30 max-w-4xl mx-auto">
          <CardHeader>
            <div className="flex items-center justify-between">
              <div className="flex items-center space-x-4">
                <Badge 
                  variant="outline" 
                  className={`${
                    currentQuestion.difficulty === 'Easy' ? 'bg-green-500' :
                    currentQuestion.difficulty === 'Medium' ? 'bg-yellow-500' : 'bg-red-500'
                  } text-white border-0`}
                >
                  {currentQuestion.difficulty}
                </Badge>
                <span className="text-sm text-gray-300">{currentQuestion.points} points</span>
              </div>
              
              <div className="flex items-center space-x-2">
                <Clock className={`h-5 w-5 ${timeRemaining <= 10 ? 'text-red-400' : 'text-gray-400'}`} />
                <span className={`font-mono text-lg ${timeRemaining <= 10 ? 'text-red-400' : 'text-white'}`}>
                  {Math.floor(timeRemaining / 60)}:{(timeRemaining % 60).toString().padStart(2, '0')}
                </span>
              </div>
            </div>
          </CardHeader>
          
          <CardContent className="space-y-6">
            <div>
              <CardTitle className="text-2xl mb-6 leading-relaxed text-white">
                {currentQuestion.question}
              </CardTitle>
              
              {currentQuestion.image_url && (
                <div className="mb-6 flex justify-center">
                  <img 
                    src={resolveQuestionImageUrl(currentQuestion.image_url)} 
                    alt="Question illustration"
                    className="max-w-full max-h-64 rounded-lg border border-green-500/30 shadow-lg"
                    onError={(e) => {
                      e.target.style.display = 'none';
                      toast({
                        title: "Image not available",
                        description: "Question image could not be loaded.",
                      });
                    }}
                  />
                </div>
              )}
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {currentQuestion.options.map((option, index) => (
                <Card
                  key={index}
                  className={`cursor-pointer transition-all duration-200 hover:scale-105 ${getAnswerButtonClass(index)} ${
                    !showResult ? 'hover:shadow-lg hover:shadow-green-500/20' : ''
                  }`}
                  onClick={() => handleAnswerSelect(index)}
                >
                  <CardContent className="p-6">
                    <div className="flex items-center space-x-4">
                      <div className="w-10 h-10 rounded-full border-2 border-current flex items-center justify-center text-lg font-bold">
                        {String.fromCharCode(65 + index)}
                      </div>
                      <span className="text-base font-medium flex-1">{option}</span>
                      {showResult && index === currentQuestion.correct_answer && (
                        <CheckCircle className="h-5 w-5 text-green-400" />
                      )}
                      {showResult && index === selectedAnswer && index !== currentQuestion.correct_answer && (
                        <XCircle className="h-5 w-5 text-red-400" />
                      )}
                    </div>
                  </CardContent>
                </Card>
              ))}
            </div>

            {showResult && (
              <div className="mt-6 p-4 rounded-lg bg-black/30 border border-green-500/30">
                <div className="flex items-center space-x-2 mb-2">
                  {selectedAnswer === currentQuestion.correct_answer ? (
                    <CheckCircle className="h-5 w-5 text-green-400" />
                  ) : (
                    <XCircle className="h-5 w-5 text-red-400" />
                  )}
                  <span className="font-semibold">
                    {selectedAnswer === currentQuestion.correct_answer ? 'Correct!' : 'Incorrect'}
                  </span>
                </div>
                
                {selectedAnswer !== currentQuestion.correct_answer && (
                  <p className="text-white text-sm">
                    The correct answer is: {currentQuestion.options[currentQuestion.correct_answer]}
                  </p>
                )}
                
                <div className="flex justify-between items-center mt-4">
                  <span className="text-sm text-white">
                    Points earned: {selectedAnswer === currentQuestion.correct_answer ? currentQuestion.points : 0}
                  </span>
                  
                  <Button
                    onClick={handleNextQuestion}
                    className="bg-gradient-to-r from-green-500 to-green-600 hover:from-green-600 hover:to-green-700 text-black"
                  >
                    {currentQuestionIndex < questions.length - 1 ? 'Next Question' : 'Complete Quiz'}
                  </Button>
                </div>
              </div>
            )}

            {!user.isGuest && isAnswered && (
              <div className="mt-6 p-4 rounded-lg bg-black/30 border border-green-500/30 flex justify-end">
                <Button onClick={handleNextQuestion} disabled={isSubmitting} className="bg-gradient-to-r from-green-500 to-green-600 hover:from-green-600 hover:to-green-700 text-black">
                  {isSubmitting ? 'Submitting...' : currentQuestionIndex < questions.length - 1 ? 'Next Question' : 'Complete Quiz'}
                </Button>
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
};

export default QuizInterface;
