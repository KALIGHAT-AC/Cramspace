"""Request and response contracts for private developer operations."""
from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import EmailStr

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator


MAX_CRAMCOIN_ADJUSTMENT = 1_000_000_000
VALID_USER_LEVELS = ("Novice", "Bronze", "Silver", "Gold", "Platinum", "Diamond")


class CramcoinAdjustmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: Literal["add", "deduct", "set"]
    # For `set`, amount is the desired new balance. For add/deduct it is a delta.
    amount: StrictInt = Field(ge=0, le=MAX_CRAMCOIN_ADJUSTMENT)
    reason: str = Field(min_length=10, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=64)

    @field_validator("reason", mode="before")
    @classmethod
    def trim_reason(cls, value):
        if not isinstance(value, str):
            raise ValueError("Reason must be text")
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Reason must contain at least 10 non-whitespace characters")
        return value

    @field_validator("idempotency_key")
    @classmethod
    def canonicalize_idempotency_key(cls, value: str) -> str:
        try:
            return str(UUID(value))
        except (ValueError, AttributeError):
            raise ValueError("Idempotency key must be a UUID") from None

    @model_validator(mode="after")
    def require_positive_delta(self):
        if self.operation in {"add", "deduct"} and self.amount == 0:
            raise ValueError("Add and deduct amounts must be greater than zero")
        return self


class DeveloperAccountDeletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=10, max_length=500)
    idempotency_key: UUID

    @field_validator("reason", mode="before")
    @classmethod
    def validate_deletion_reason(cls, value):
        if not isinstance(value, str):
            raise ValueError("Reason must be text")
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Reason must contain at least 10 non-whitespace characters")
        return value


class DeveloperAccountDeletionResponse(BaseModel):
    deletion_id: str
    deleted_user_ref: str
    outcome: Literal["deleted"]
    message: str
    deleted_at: datetime


class DeveloperLevelAdjustmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_level: Literal["Novice", "Bronze", "Silver", "Gold", "Platinum", "Diamond"]
    reason: str = Field(min_length=10, max_length=500)
    idempotency_key: UUID

    @field_validator("reason", mode="before")
    @classmethod
    def validate_level_reason(cls, value):
        if not isinstance(value, str):
            raise ValueError("Reason must be text")
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Reason must contain at least 10 non-whitespace characters")
        return value


class DeveloperLevelAdjustmentRecord(BaseModel):
    adjustment_id: str
    idempotency_key: str
    developer_user_id: str
    target_user_id: str
    previous_level: str
    new_level: str
    level_progression_points: int
    reason: str
    created_at: datetime
    outcome: Literal["applied", "no_change"]


class DeveloperUserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=3, max_length=20)
    email: EmailStr | None = None
    password: str = Field(min_length=6, max_length=50)
    idempotency_key: UUID


class DeveloperCreatedUserResponse(BaseModel):
    id: str
    username: str
    email: EmailStr
    email_verified: bool
    is_active: bool
    cramcoins: int
    level: str
    level_progression_points: int
    created_at: datetime
    creation_source: Literal["developer_dashboard"]
    idempotency_key: str
    outcome: Literal["created"]


class CramcoinAdjustmentRecord(BaseModel):
    adjustment_id: str
    idempotency_key: str
    developer_user_id: str
    target_user_id: str
    operation: Literal["add", "deduct", "set"]
    requested_amount: int
    previous_balance: int
    new_balance: int
    actual_change: int
    reason: str
    created_at: datetime


class CramcoinAdjustmentHistory(BaseModel):
    items: list[CramcoinAdjustmentRecord]
    limit: int
    skip: int


class ChapterAccessMutationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chapter_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=10, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=64)

    @field_validator("reason", mode="before")
    @classmethod
    def trim_chapter_access_reason(cls, value):
        if not isinstance(value, str):
            raise ValueError("Reason must be text")
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Reason must contain at least 10 non-whitespace characters")
        return value

    @field_validator("idempotency_key")
    @classmethod
    def canonicalize_chapter_access_key(cls, value: str) -> str:
        try:
            return str(UUID(value))
        except (ValueError, AttributeError):
            raise ValueError("Idempotency key must be a UUID") from None


class ChapterAccessAuditRecord(BaseModel):
    record_id: str | None = None
    idempotency_key: str | None = None
    developer_user_id: str | None = None
    target_user_id: str
    chapter_id: str
    operation: Literal["grant", "revoke", "purchase", "legacy_access"]
    entitlement_source: str | None = None
    outcome: str
    entitlement_id: str | None = None
    reason: str | None = None
    created_at: datetime | None = None
    record_type: str | None = None
    chapter_name: str | None = None
    chapter_exists: bool | None = None
    current_global_status: dict | None = None


class ChapterAccessAuditHistory(BaseModel):
    items: list[ChapterAccessAuditRecord]
    limit: int
    skip: int
    total: int = 0


MAX_CONTENT_TEXT = 2000
MAX_CHAPTER_PRICE = 1_000_000_000


class DeveloperContentMutationBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=10, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=64)

    @field_validator("reason", mode="before")
    @classmethod
    def trim_content_reason(cls, value):
        if not isinstance(value, str):
            raise ValueError("Reason must be text")
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Reason must contain at least 10 non-whitespace characters")
        return value

    @field_validator("idempotency_key")
    @classmethod
    def canonicalize_content_key(cls, value: str) -> str:
        try:
            return str(UUID(value))
        except (ValueError, AttributeError):
            raise ValueError("Idempotency key must be a UUID") from None


def _nonempty_content_text(value):
    if not isinstance(value, str):
        raise ValueError("Value must be text")
    value = value.strip()
    if not value or len(value) > MAX_CONTENT_TEXT:
        raise ValueError("Value must contain between 1 and 2000 characters")
    return value


class DeveloperSubjectCreate(DeveloperContentMutationBase):
    name: str = Field(min_length=1, max_length=100)
    icon: str = Field(min_length=1, max_length=200)
    color: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=MAX_CONTENT_TEXT)
    is_active: bool = True

    @field_validator("name", "icon", "color", mode="before")
    @classmethod
    def trim_subject_text(cls, value):
        return _nonempty_content_text(value)

    @field_validator("description", mode="before")
    @classmethod
    def trim_subject_description(cls, value):
        return None if value is None else _nonempty_content_text(value)


class DeveloperSubjectUpdate(DeveloperContentMutationBase):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    icon: str | None = Field(default=None, min_length=1, max_length=200)
    color: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=MAX_CONTENT_TEXT)
    is_active: bool | None = None

    @field_validator("name", "icon", "color", mode="before")
    @classmethod
    def trim_optional_subject_text(cls, value):
        return None if value is None else _nonempty_content_text(value)

    @field_validator("description", mode="before")
    @classmethod
    def trim_optional_subject_description(cls, value):
        return None if value is None else _nonempty_content_text(value)

    @model_validator(mode="after")
    def require_subject_change(self):
        if not self.model_fields_set.intersection({"name", "icon", "color", "description", "is_active"}):
            raise ValueError("At least one subject field must be supplied")
        return self


class DeveloperChapterCreate(DeveloperContentMutationBase):
    subject_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=MAX_CONTENT_TEXT)
    difficulty: Literal["Easy", "Medium", "Hard"]
    order_index: StrictInt = Field(ge=0, le=1_000_000)
    is_active: bool = True
    is_locked: bool = False
    unlock_cost: StrictInt = Field(default=0, ge=0, le=MAX_CHAPTER_PRICE)

    @field_validator("subject_id", "name", mode="before")
    @classmethod
    def trim_chapter_text(cls, value):
        return _nonempty_content_text(value)

    @field_validator("description", mode="before")
    @classmethod
    def trim_chapter_description(cls, value):
        return None if value is None else _nonempty_content_text(value)


class DeveloperChapterUpdate(DeveloperContentMutationBase):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=MAX_CONTENT_TEXT)
    difficulty: Literal["Easy", "Medium", "Hard"] | None = None
    order_index: StrictInt | None = Field(default=None, ge=0, le=1_000_000)
    is_active: bool | None = None
    is_locked: bool | None = None
    unlock_cost: StrictInt | None = Field(default=None, ge=0, le=MAX_CHAPTER_PRICE)

    @field_validator("name", mode="before")
    @classmethod
    def trim_optional_chapter_name(cls, value):
        return None if value is None else _nonempty_content_text(value)

    @field_validator("description", mode="before")
    @classmethod
    def trim_optional_chapter_description(cls, value):
        return None if value is None else _nonempty_content_text(value)

    @model_validator(mode="after")
    def require_chapter_change(self):
        if not self.model_fields_set.intersection({"name", "description", "difficulty", "order_index", "is_active", "is_locked", "unlock_cost"}):
            raise ValueError("At least one chapter field must be supplied")
        return self


class DeveloperSubjectResponse(BaseModel):
    id: str
    name: str
    icon: str
    color: str
    description: str | None = None
    is_active: bool = True
    created_at: datetime | None = None
    chapters_count: int = 0


class DeveloperChapterResponse(BaseModel):
    id: str
    subject_id: str
    name: str
    description: str | None = None
    questions_count: int = 0
    difficulty: str
    order_index: int = 0
    is_active: bool = True
    is_locked: bool = False
    unlock_cost: int = 0
    created_at: datetime | None = None


class DeveloperContentPage(BaseModel):
    items: list[dict]
    limit: int
    skip: int
    total: int


class DeveloperQuestionMutationBase(DeveloperContentMutationBase):
    pass


class DeveloperQuestionCreate(DeveloperQuestionMutationBase):
    chapter_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=5000)
    options: list[str] = Field(min_length=2, max_length=6)
    correct_answer: StrictInt = Field(ge=0)
    points: StrictInt = Field(default=10, ge=1, le=1_000_000)
    time_limit: StrictInt = Field(default=30, ge=10, le=3600)
    difficulty: Literal["Easy", "Medium", "Hard"]
    explanation: str | None = Field(default=None, max_length=5000)
    image_url: str | None = Field(default=None, max_length=2048)
    is_active: bool = True

    @field_validator("chapter_id", "question", mode="before")
    @classmethod
    def trim_question_text(cls, value):
        return _nonempty_content_text(value)

    @field_validator("options", mode="before")
    @classmethod
    def validate_question_options(cls, value):
        if not isinstance(value, list) or not 2 <= len(value) <= 6:
            raise ValueError("Questions require between 2 and 6 answer options")
        return [_nonempty_content_text(option) for option in value]

    @field_validator("explanation", "image_url", mode="before")
    @classmethod
    def trim_optional_question_text(cls, value):
        return None if value is None else _nonempty_content_text(value)

    @field_validator("question")
    @classmethod
    def check_question_length(cls, value):
        if len(value) > 5000:
            raise ValueError("Question text is too long")
        return value

    @model_validator(mode="after")
    def validate_correct_answer(self):
        if self.correct_answer >= len(self.options):
            raise ValueError("Correct-answer index must reference an available option")
        return self


class DeveloperQuestionUpdate(DeveloperQuestionMutationBase):
    question: str | None = Field(default=None, min_length=1, max_length=5000)
    options: list[str] | None = Field(default=None, min_length=2, max_length=6)
    correct_answer: StrictInt | None = Field(default=None, ge=0)
    points: StrictInt | None = Field(default=None, ge=1, le=1_000_000)
    time_limit: StrictInt | None = Field(default=None, ge=10, le=3600)
    difficulty: Literal["Easy", "Medium", "Hard"] | None = None
    explanation: str | None = Field(default=None, max_length=5000)
    image_url: str | None = Field(default=None, max_length=2048)
    is_active: bool | None = None

    @field_validator("question", mode="before")
    @classmethod
    def trim_optional_question(cls, value):
        return None if value is None else _nonempty_content_text(value)

    @field_validator("options", mode="before")
    @classmethod
    def validate_optional_options(cls, value):
        if value is None:
            return None
        if not isinstance(value, list) or not 2 <= len(value) <= 6:
            raise ValueError("Questions require between 2 and 6 answer options")
        return [_nonempty_content_text(option) for option in value]

    @field_validator("explanation", "image_url", mode="before")
    @classmethod
    def trim_update_question_text(cls, value):
        return None if value is None else _nonempty_content_text(value)

    @model_validator(mode="after")
    def validate_update_question(self):
        fields = {"question", "options", "correct_answer", "points", "time_limit", "difficulty", "explanation", "image_url", "is_active"}
        if not self.model_fields_set.intersection(fields):
            raise ValueError("At least one question field must be supplied")
        if self.correct_answer is not None and self.options is not None and self.correct_answer >= len(self.options):
            raise ValueError("Correct-answer index must reference an available option")
        return self


class DeveloperQuestionStatusRequest(DeveloperQuestionMutationBase):
    pass


class DeveloperQuestionResponse(BaseModel):
    id: str
    subject_id: str
    chapter_id: str
    question: str
    options: list[str]
    correct_answer: int
    points: int
    time_limit: int
    difficulty: str
    explanation: str | None = None
    image_url: str | None = None
    is_active: bool = True
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


class DeveloperQuestionVersion(BaseModel):
    question_id: str
    version: int
    subject_id: str
    chapter_id: str
    question: str
    options: list[str]
    correct_answer: int
    points: int
    time_limit: int
    difficulty: str
    explanation: str | None = None
    image_url: str | None = None
    is_active: bool = True
    version_created_at: datetime
    developer_user_id: str | None = None
    origin: str = "developer_edit"
