// Mock data for Cramspace platform
export const subjects = [
  {
    id: 'math',
    name: 'Mathematics',
    icon: '🧮',
    color: 'bg-blue-500',
    chapters: [
      { id: 'algebra', name: 'Algebra', questionsCount: 25, difficulty: 'Medium' },
      { id: 'geometry', name: 'Geometry', questionsCount: 30, difficulty: 'Hard' },
      { id: 'calculus', name: 'Calculus', questionsCount: 20, difficulty: 'Hard' },
      { id: 'statistics', name: 'Statistics', questionsCount: 15, difficulty: 'Easy' }
    ]
  },
  {
    id: 'science',
    name: 'Science',
    icon: '🔬',
    color: 'bg-green-500',
    chapters: [
      { id: 'physics', name: 'Physics', questionsCount: 35, difficulty: 'Hard' },
      { id: 'chemistry', name: 'Chemistry', questionsCount: 28, difficulty: 'Medium' },
      { id: 'biology', name: 'Biology', questionsCount: 32, difficulty: 'Medium' }
    ]
  },
  {
    id: 'history',
    name: 'History',
    icon: '📚',
    color: 'bg-amber-500',
    chapters: [
      { id: 'ancient', name: 'Ancient History', questionsCount: 22, difficulty: 'Medium' },
      { id: 'modern', name: 'Modern History', questionsCount: 18, difficulty: 'Easy' },
      { id: 'world-wars', name: 'World Wars', questionsCount: 25, difficulty: 'Medium' }
    ]
  },
  {
    id: 'english',
    name: 'English',
    icon: '📝',
    color: 'bg-purple-500',
    chapters: [
      { id: 'grammar', name: 'Grammar', questionsCount: 40, difficulty: 'Easy' },
      { id: 'literature', name: 'Literature', questionsCount: 30, difficulty: 'Medium' },
      { id: 'writing', name: 'Writing Skills', questionsCount: 20, difficulty: 'Hard' }
    ]
  }
];

// Sample questions database with correct answers
export const questionsDB = {
  // Mathematics - Algebra
  'math-algebra': [
    {
      id: 'alg1',
      question: 'Solve for x: 2x + 5 = 13',
      options: ['x = 3', 'x = 4', 'x = 5', 'x = 6'],
      correctAnswer: 1,
      points: 10,
      timeLimit: 30,
      difficulty: 'Easy'
    },
    {
      id: 'alg2',
      question: 'What is the value of x in the equation x² - 4x + 4 = 0?',
      options: ['x = 1', 'x = 2', 'x = 3', 'x = 4'],
      correctAnswer: 1,
      points: 15,
      timeLimit: 45,
      difficulty: 'Medium'
    },
    {
      id: 'alg3',
      question: 'Simplify: (x + 3)(x - 3)',
      options: ['x² - 9', 'x² + 9', 'x² - 6x - 9', 'x² + 6x + 9'],
      correctAnswer: 0,
      points: 12,
      timeLimit: 40,
      difficulty: 'Medium'
    }
  ],
  
  // Science - Physics
  'science-physics': [
    {
      id: 'phy1',
      question: 'What is the speed of light in vacuum?',
      options: ['3 × 10⁸ m/s', '3 × 10⁷ m/s', '3 × 10⁹ m/s', '3 × 10⁶ m/s'],
      correctAnswer: 0,
      points: 10,
      timeLimit: 25,
      difficulty: 'Easy'
    },
    {
      id: 'phy2',
      question: 'Which law states that force equals mass times acceleration?',
      options: ['First Law of Motion', 'Second Law of Motion', 'Third Law of Motion', 'Law of Gravitation'],
      correctAnswer: 1,
      points: 12,
      timeLimit: 30,
      difficulty: 'Easy'
    },
    {
      id: 'phy3',
      question: 'What is the SI unit of electric current?',
      options: ['Volt', 'Ampere', 'Ohm', 'Watt'],
      correctAnswer: 1,
      points: 8,
      timeLimit: 20,
      difficulty: 'Easy'
    }
  ],
  
  // History - Ancient
  'history-ancient': [
    {
      id: 'his1',
      question: 'Which empire was ruled by Julius Caesar?',
      options: ['Greek Empire', 'Roman Empire', 'Persian Empire', 'Egyptian Empire'],
      correctAnswer: 1,
      points: 10,
      timeLimit: 30,
      difficulty: 'Easy'
    },
    {
      id: 'his2',
      question: 'In which year did the Battle of Hastings take place?',
      options: ['1066', '1054', '1072', '1089'],
      correctAnswer: 0,
      points: 15,
      timeLimit: 35,
      difficulty: 'Medium'
    }
  ],
  
  // English - Grammar
  'english-grammar': [
    {
      id: 'eng1',
      question: 'Which is the correct plural form of "child"?',
      options: ['childs', 'childrens', 'children', 'child'],
      correctAnswer: 2,
      points: 8,
      timeLimit: 20,
      difficulty: 'Easy'
    },
    {
      id: 'eng2',
      question: 'Identify the verb in this sentence: "The cat sleeps peacefully."',
      options: ['cat', 'sleeps', 'peacefully', 'the'],
      correctAnswer: 1,
      points: 10,
      timeLimit: 25,
      difficulty: 'Easy'
    }
  ]
};

// Mock leaderboard data
export const leaderboardData = [
  { rank: 1, inGameName: 'MathMaster2024', cramcoins: 15420, level: 'Diamond', streak: 45 },
  { rank: 2, inGameName: 'ScienceWhiz', cramcoins: 14850, level: 'Platinum', streak: 38 },
  { rank: 3, inGameName: 'HistoryBuff', cramcoins: 13920, level: 'Platinum', streak: 32 },
  { rank: 4, inGameName: 'QuizChampion', cramcoins: 12750, level: 'Gold', streak: 28 },
  { rank: 5, inGameName: 'BrainStormer', cramcoins: 11680, level: 'Gold', streak: 25 },
  { rank: 6, inGameName: 'StudyGuru', cramcoins: 10590, level: 'Silver', streak: 22 },
  { rank: 7, inGameName: 'KnowledgeSeeker', cramcoins: 9840, level: 'Silver', streak: 19 },
  { rank: 8, inGameName: 'SmartLearner', cramcoins: 8920, level: 'Bronze', streak: 15 },
  { rank: 9, inGameName: 'PuzzleSolver', cramcoins: 7850, level: 'Bronze', streak: 12 },
  { rank: 10, inGameName: 'CurrentUser', cramcoins: 6420, level: 'Bronze', streak: 8 }
];

// Mock user profile data
export const userProfile = {
  inGameName: 'CurrentUser',
  email: 'user@example.com',
  cramcoins: 6420,
  level: 'Bronze',
  totalQuestions: 156,
  correctAnswers: 124,
  accuracy: 79.5,
  streak: 8,
  totalTime: '24h 35m',
  joinDate: '2024-01-15',
  achievements: [
    { id: 'first_100', name: 'Century Club', description: 'Answer 100 questions correctly', unlocked: true },
    { id: 'week_streak', name: 'Week Warrior', description: 'Maintain 7-day streak', unlocked: true },
    { id: 'math_master', name: 'Math Master', description: 'Complete all Math chapters', unlocked: false },
    { id: 'speed_demon', name: 'Speed Demon', description: 'Answer 10 questions in under 2 minutes', unlocked: false }
  ]
};

// Mock daily quests
export const dailyQuests = [
  { id: 'daily1', title: 'Answer 5 questions correctly', progress: 3, target: 5, reward: 50, completed: false },
  { id: 'daily2', title: 'Complete 1 chapter', progress: 0, target: 1, reward: 100, completed: false },
  { id: 'daily3', title: 'Maintain your streak', progress: 1, target: 1, reward: 25, completed: true }
];