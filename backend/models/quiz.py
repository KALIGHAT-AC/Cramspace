from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime
from enum import Enum
import uuid

class Difficulty(str, Enum):
    EASY = "Easy"
    MEDIUM = "Medium"
    HARD = "Hard"

class Subject(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    icon: str
    color: str
    description: Optional[str] = None
    is_active: bool = True
    created_at: datetime = Field(default_factory=datetime.utcnow)

class Chapter(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    subject_id: str
    name: str
    description: Optional[str] = None
    questions_count: int = 0
    difficulty: Difficulty
    order_index: int = 0
    is_active: bool = True
    is_locked: bool = False
    unlock_cost: int = 0  # Cost in Cramcoins to unlock
    created_at: datetime = Field(default_factory=datetime.utcnow)

class Question(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    subject_id: str
    chapter_id: str
    question: str
    options: List[str] = Field(..., min_items=2, max_items=6)
    correct_answer: int = Field(..., ge=0)  # index of correct answer
    points: int = Field(default=10, ge=1)
    time_limit: int = Field(default=30, ge=10)  # seconds
    difficulty: Difficulty
    explanation: Optional[str] = None
    image_url: Optional[str] = None  # URL or path to question image
    is_active: bool = True
    version: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

class QuestionResponse(BaseModel):
    id: str
    question: str
    options: List[str]
    points: int
    time_limit: int
    difficulty: str
    image_url: Optional[str] = None

class QuizAttempt(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    subject_id: str
    chapter_id: str
    questions: List[str]  # question IDs
    # Start-time grading/display snapshots are kept server-side on the attempt.
    # Legacy attempts have this field absent and use an explicitly marked fallback.
    question_snapshots: List[dict] = Field(default_factory=list)
    snapshot_mode: Optional[str] = None
    started_at: datetime = Field(default_factory=datetime.utcnow)
    completed_at: Optional[datetime] = None
    total_questions: int
    correct_answers: int = 0
    total_score: int = 0
    accuracy: float = 0.0
    total_time_spent: int = 0  # seconds
    is_completed: bool = False
    result: Optional[dict] = None

class QuizAnswerSubmission(BaseModel):
    question_id: str
    selected_answer: Optional[int] = Field(default=None, ge=0)  # None if unanswered
    time_spent: int = Field(default=0, ge=0)  # seconds

class QuizSubmission(BaseModel):
    quiz_attempt_id: str
    answers: List[QuizAnswerSubmission]
    total_time: Optional[int] = Field(default=None, ge=0)  # client hint; server derives from answers

class QuizStartResponse(BaseModel):
    attempt_id: str
    subject_id: str
    chapter_id: str
    questions: List[QuestionResponse]

class QuizAnswerReview(BaseModel):
    question_id: str
    question: str
    options: List[str]
    selected_answer: Optional[int]
    correct_answer: int
    is_correct: bool
    points_earned: int
    points_possible: int
    time_spent: int
    explanation: Optional[str] = None
    image_url: Optional[str] = None

class QuizResult(BaseModel):
    id: str
    attempt_id: str
    user_id: str
    subject_name: str
    chapter_name: str
    total_questions: int
    correct_answers: int
    incorrect_answers: int
    unanswered_questions: int
    total_possible_score: int
    total_score: int
    accuracy: float
    total_time: int
    cramcoins_earned: int
    bonus_coins: int
    completed_at: datetime
    answers: List[QuizAnswerReview]

class DailyQuest(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    template_id: Optional[str] = None
    title: str
    description: str
    quest_type: str
    target_value: int
    current_progress: int = 0
    reward_coins: int
    config: dict = Field(default_factory=dict)
    is_completed: bool = False
    is_claimed: bool = False
    claimed_at: Optional[datetime] = None
    progress_subject_ids: List[str] = Field(default_factory=list)
    date: str = Field(default_factory=lambda: datetime.utcnow().strftime("%Y-%m-%d"))
    expires_at: datetime = Field(default_factory=lambda: datetime.utcnow().replace(hour=23, minute=59, second=59))

class DailyQuestMilestone(BaseModel):
    completed_count: int = 0
    total_quests: int = 4
    progress_percent: int = 0
    reward_coins: int = 100
    is_claimed: bool = False
    claimed_at: Optional[datetime] = None
    can_claim: bool = False

class UserDailyQuests(BaseModel):
    user_id: str
    date: str  # YYYY-MM-DD format
    quests: List[DailyQuest]
    completed_count: int = 0
    total_coins_earned: int = 0
    selection_version: int = 1
    milestone: Optional[DailyQuestMilestone] = None
