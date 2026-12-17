from pydantic import BaseModel, ConfigDict, Field, EmailStr, SecretStr
from typing import List, Optional, Literal
from datetime import datetime
import uuid
from uuid import UUID

class Achievement(BaseModel):
    id: str
    name: str
    description: str
    unlocked: bool = False
    unlock_date: Optional[datetime] = None

class UserCreate(BaseModel):
    email: EmailStr
    in_game_name: str = Field(..., min_length=3, max_length=20)
    password: str = Field(..., min_length=6, max_length=50)

class UserLogin(BaseModel):
    email: EmailStr
    password: str


class RegistrationOtpVerify(BaseModel):
    registration_id: UUID
    otp: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")


class RegistrationOtpResend(BaseModel):
    registration_id: UUID


class RegistrationRecoveryRequest(BaseModel):
    registration_id: UUID


class SelfAccountDeletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: SecretStr = Field(min_length=1, max_length=50)
    confirmation: str = Field(pattern=r"^DELETE MY ACCOUNT$")
    idempotency_key: UUID


class ChapterEntitlement(BaseModel):
    entitlement_id: str
    chapter_id: str
    source: Literal["purchase", "developer_grant"]
    created_at: datetime = Field(default_factory=datetime.utcnow)
    developer_user_id: Optional[str] = None
    request_key: Optional[str] = None
    legacy_access_preserved: bool = False

class UserProfile(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    email: EmailStr
    # New accounts persist a canonical identity key. Legacy records may omit it;
    # account lookup falls back to case-insensitive matching on `email`.
    normalized_email: Optional[str] = None
    in_game_name: str
    password_hash: str
    # False until an ownership-verification flow proves control of the address.
    email_verified: bool = False
    cramcoins: int = 0
    level: str = "Novice"
    # Gameplay-earned progression is separate from the spendable wallet.
    level_progression_points: int = 0
    level_baseline: Optional[str] = None
    level_baseline_points: Optional[int] = None
    total_questions: int = 0
    correct_answers: int = 0
    accuracy: float = 0.0
    streak: int = 0
    best_streak: int = 0
    total_time: int = 0  # in minutes
    join_date: datetime = Field(default_factory=datetime.utcnow)
    last_login: Optional[datetime] = None
    last_active: Optional[datetime] = None
    achievements: List[Achievement] = []
    unlocked_chapters: List[str] = []  # List of chapter IDs that user has unlocked
    # New explicit provenance. Existing unlocked_chapters without a matching
    # entry remain legacy access of unknown origin and are preserved.
    chapter_entitlements: List[ChapterEntitlement] = Field(default_factory=list)
    profile_picture_url: Optional[str] = None
    is_active: bool = True
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

class UserResponse(BaseModel):
    id: str
    email: str
    profile_picture_url: Optional[str] = None
    email_verified: bool = False
    in_game_name: str
    cramcoins: int
    level: str
    level_progression_points: int = 0
    level_baseline: Optional[str] = None
    level_baseline_points: Optional[int] = None
    total_questions: int
    correct_answers: int
    accuracy: float
    streak: int
    best_streak: int
    total_time: str
    join_date: str
    last_login: Optional[str]
    achievements: List[Achievement]
    unlocked_chapters: List[str] = []

class UserStats(BaseModel):
    user_id: str
    subject_progress: dict = {}  # subject_id -> percentage
    chapter_completion: dict = {}  # chapter_id -> completed
    daily_streak_count: int = 0
    weekly_questions: int = 0
    monthly_questions: int = 0
    favorite_subject: Optional[str] = None
    average_accuracy: float = 0.0
    fastest_completion: int = 0  # seconds
    total_study_sessions: int = 0

class LeaderboardEntry(BaseModel):
    rank: int
    user_id: str
    in_game_name: str
    cramcoins: int
    level: str
    streak: int
    accuracy: float
    total_questions: int
    profile_picture_url: Optional[str] = None
