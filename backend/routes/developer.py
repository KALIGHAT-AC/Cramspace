"""Private developer capability and maintenance routes."""
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from uuid import UUID

from models.developer import (
    ChapterAccessAuditHistory,
    ChapterAccessAuditRecord,
    ChapterAccessMutationRequest,
    CramcoinAdjustmentHistory,
    CramcoinAdjustmentRecord,
    CramcoinAdjustmentRequest,
    DeveloperAccountDeletionRequest,
    DeveloperAccountDeletionResponse,
    DeveloperLevelAdjustmentRequest,
    DeveloperLevelAdjustmentRecord,
    DeveloperUserCreateRequest,
    DeveloperCreatedUserResponse,
    DeveloperChapterCreate,
    DeveloperChapterResponse,
    DeveloperChapterUpdate,
    DeveloperContentPage,
    DeveloperSubjectCreate,
    DeveloperSubjectResponse,
    DeveloperSubjectUpdate,
    DeveloperQuestionCreate,
    DeveloperQuestionResponse,
    DeveloperQuestionStatusRequest,
    DeveloperQuestionUpdate,
)
from services.developer_service import DeveloperService, get_developer_service
from services.chapter_access_service import (
    DeveloperChapterAccessService,
    get_chapter_access_service,
)
from services.developer_content_service import DeveloperContentService, get_developer_content_service
from services.developer_question_service import DeveloperQuestionService, get_developer_question_service
from services.developer_user_inspection_service import (
    DeveloperUserInspectionService,
    get_developer_user_inspection_service,
)
from services.developer_account_deletion_service import (
    DeveloperAccountDeletionService,
    get_developer_account_deletion_service,
)
from services.developer_level_service import DeveloperLevelService, get_developer_level_service
from services.developer_user_creation_service import (
    DeveloperUserCreationService,
    get_developer_user_creation_service,
)
from services.question_image_service import store_question_image
from services.leaderboard_reward_service import LeaderboardRewardService, get_leaderboard_reward_service
from utils.developer_auth import require_developer

router = APIRouter()


@router.post("/leaderboard-rewards/process", response_model=dict)
async def process_leaderboard_rewards(
    _: str = Depends(require_developer),
    reward_service: LeaderboardRewardService = Depends(get_leaderboard_reward_service),
) -> dict:
    """Process closed periods from historical balance events; gaps fail closed."""
    return await reward_service.process_completed_periods()


@router.post("/users", response_model=DeveloperCreatedUserResponse, status_code=status.HTTP_201_CREATED)
async def create_developer_student_account(
    request: DeveloperUserCreateRequest,
    developer_user_id: str = Depends(require_developer),
    creation_service: DeveloperUserCreationService = Depends(get_developer_user_creation_service),
) -> dict:
    """Provision one student account with an unverified email address."""
    return await creation_service.create_user(developer_user_id, request)


@router.post("/question-images", status_code=status.HTTP_201_CREATED)
async def upload_developer_question_image(
    file: UploadFile = File(...),
    _: str = Depends(require_developer),
) -> dict:
    """Upload one validated question image for use in question.image_url."""
    try:
        return await store_question_image(file)
    finally:
        await file.close()


@router.get("/me", response_model=dict)
async def developer_capability(_: str = Depends(require_developer)) -> dict:
    """Confirm that the caller passed the backend developer authorization check."""
    return {"developer_access": True}


@router.get("/users", response_model=dict)
async def list_developer_users(
    limit: int = Query(default=50, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    search: str | None = Query(default=None, max_length=100),
    is_active: bool | None = None,
    sort_by: str = Query(default="created_at", pattern="^(created_at|username|cramcoins)$"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    _: str = Depends(require_developer),
    inspection: DeveloperUserInspectionService = Depends(get_developer_user_inspection_service),
) -> dict:
    return await inspection.list_users(limit, skip, search, is_active, sort_by, sort_order)


@router.get("/users/{user_id}", response_model=dict)
async def inspect_developer_user(
    user_id: str,
    _: str = Depends(require_developer),
    inspection: DeveloperUserInspectionService = Depends(get_developer_user_inspection_service),
) -> dict:
    return await inspection.get_user(user_id)


@router.delete("/users/{user_id}", response_model=DeveloperAccountDeletionResponse)
async def delete_developer_student_account(
    user_id: UUID,
    request: DeveloperAccountDeletionRequest,
    developer_user_id: str = Depends(require_developer),
    deletion_service: DeveloperAccountDeletionService = Depends(get_developer_account_deletion_service),
) -> dict:
    """Permanently remove one student account and its personal learning data."""
    return await deletion_service.delete_user(developer_user_id, str(user_id), request)


@router.post(
    "/users/{user_id}/level-adjustments",
    response_model=DeveloperLevelAdjustmentRecord,
)
async def adjust_developer_user_level(
    user_id: UUID,
    request: DeveloperLevelAdjustmentRequest,
    developer_user_id: str = Depends(require_developer),
    level_service: DeveloperLevelService = Depends(get_developer_level_service),
) -> dict:
    return await level_service.adjust_level(developer_user_id, str(user_id), request)


@router.get("/users/{user_id}/quiz-history", response_model=dict)
async def get_developer_user_quiz_history(
    user_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    _: str = Depends(require_developer),
    inspection: DeveloperUserInspectionService = Depends(get_developer_user_inspection_service),
) -> dict:
    return await inspection.get_quiz_history(user_id, limit, skip)


@router.get("/users/{user_id}/cramcoin-history", response_model=dict)
async def get_developer_user_cramcoin_history(
    user_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    _: str = Depends(require_developer),
    inspection: DeveloperUserInspectionService = Depends(get_developer_user_inspection_service),
) -> dict:
    return await inspection.get_cramcoin_history(user_id, limit, skip)


@router.get("/subjects", response_model=DeveloperContentPage)
async def list_developer_subjects(
    limit: int = Query(default=50, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    _: str = Depends(require_developer),
    content_service: DeveloperContentService = Depends(get_developer_content_service),
) -> dict:
    return await content_service.list_subjects(limit, skip)


@router.get("/subjects/{subject_id}", response_model=DeveloperSubjectResponse)
async def get_developer_subject(
    subject_id: str,
    _: str = Depends(require_developer),
    content_service: DeveloperContentService = Depends(get_developer_content_service),
) -> dict:
    return await content_service.get_subject(subject_id)


@router.post("/subjects", response_model=dict, status_code=201)
async def create_developer_subject(
    request: DeveloperSubjectCreate,
    developer_user_id: str = Depends(require_developer),
    content_service: DeveloperContentService = Depends(get_developer_content_service),
) -> dict:
    return await content_service.create_subject(developer_user_id, request)


@router.patch("/subjects/{subject_id}", response_model=dict)
async def update_developer_subject(
    subject_id: str,
    request: DeveloperSubjectUpdate,
    developer_user_id: str = Depends(require_developer),
    content_service: DeveloperContentService = Depends(get_developer_content_service),
) -> dict:
    return await content_service.update_subject(developer_user_id, subject_id, request)


@router.get("/chapters", response_model=DeveloperContentPage)
async def list_developer_chapters(
    subject_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    skip: int = Query(default=0, ge=0),
    _: str = Depends(require_developer),
    content_service: DeveloperContentService = Depends(get_developer_content_service),
) -> dict:
    return await content_service.list_chapters(limit, skip, subject_id)


@router.get("/chapters/{chapter_id}", response_model=DeveloperChapterResponse)
async def get_developer_chapter(
    chapter_id: str,
    _: str = Depends(require_developer),
    content_service: DeveloperContentService = Depends(get_developer_content_service),
) -> dict:
    return await content_service.get_chapter(chapter_id)


@router.post("/chapters", response_model=dict, status_code=201)
async def create_developer_chapter(
    request: DeveloperChapterCreate,
    developer_user_id: str = Depends(require_developer),
    content_service: DeveloperContentService = Depends(get_developer_content_service),
) -> dict:
    return await content_service.create_chapter(developer_user_id, request)


@router.patch("/chapters/{chapter_id}", response_model=dict)
async def update_developer_chapter(
    chapter_id: str,
    request: DeveloperChapterUpdate,
    developer_user_id: str = Depends(require_developer),
    content_service: DeveloperContentService = Depends(get_developer_content_service),
) -> dict:
    return await content_service.update_chapter(developer_user_id, chapter_id, request)


@router.get("/questions", response_model=DeveloperContentPage)
async def list_developer_questions(
    subject_id: str | None = None,
    chapter_id: str | None = None,
    is_active: bool | None = None,
    difficulty: str | None = None,
    search: str | None = Query(default=None, min_length=1, max_length=100),
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0),
    _: str = Depends(require_developer),
    question_service: DeveloperQuestionService = Depends(get_developer_question_service),
) -> dict:
    if difficulty is not None and difficulty not in {"Easy", "Medium", "Hard"}:
        raise HTTPException(status_code=422, detail="Difficulty must be Easy, Medium or Hard.")
    return await question_service.list_questions(
        limit, skip, subject_id, chapter_id, is_active, difficulty, search
    )


@router.get("/questions/{question_id}/versions", response_model=dict)
async def get_developer_question_versions(
    question_id: str,
    _: str = Depends(require_developer),
    question_service: DeveloperQuestionService = Depends(get_developer_question_service),
) -> dict:
    return await question_service.get_versions(question_id)


@router.get("/questions/{question_id}", response_model=DeveloperQuestionResponse)
async def get_developer_question(
    question_id: str,
    _: str = Depends(require_developer),
    question_service: DeveloperQuestionService = Depends(get_developer_question_service),
) -> dict:
    return await question_service.get_question(question_id)


@router.post("/questions", response_model=dict, status_code=201)
async def create_developer_question(
    request: DeveloperQuestionCreate,
    developer_user_id: str = Depends(require_developer),
    question_service: DeveloperQuestionService = Depends(get_developer_question_service),
) -> dict:
    return await question_service.create_question(developer_user_id, request)


@router.patch("/questions/{question_id}", response_model=dict)
async def update_developer_question(
    question_id: str,
    request: DeveloperQuestionUpdate,
    developer_user_id: str = Depends(require_developer),
    question_service: DeveloperQuestionService = Depends(get_developer_question_service),
) -> dict:
    return await question_service.update_question(developer_user_id, question_id, request)


@router.post("/questions/{question_id}/activate", response_model=dict)
async def activate_developer_question(
    question_id: str,
    request: DeveloperQuestionStatusRequest,
    developer_user_id: str = Depends(require_developer),
    question_service: DeveloperQuestionService = Depends(get_developer_question_service),
) -> dict:
    return await question_service.update_question(developer_user_id, question_id, request, forced_active=True)


@router.post("/questions/{question_id}/deactivate", response_model=dict)
async def deactivate_developer_question(
    question_id: str,
    request: DeveloperQuestionStatusRequest,
    developer_user_id: str = Depends(require_developer),
    question_service: DeveloperQuestionService = Depends(get_developer_question_service),
) -> dict:
    return await question_service.update_question(developer_user_id, question_id, request, forced_active=False)


@router.post(
    "/users/{user_id}/cramcoin-adjustments",
    response_model=CramcoinAdjustmentRecord,
)
async def adjust_user_cramcoins(
    user_id: str,
    adjustment: CramcoinAdjustmentRequest,
    developer_user_id: str = Depends(require_developer),
    developer_service: DeveloperService = Depends(get_developer_service),
) -> dict:
    """Apply one reasoned and idempotent balance adjustment."""
    return await developer_service.adjust_cramcoins(developer_user_id, user_id, adjustment)


@router.get(
    "/users/{user_id}/cramcoin-adjustments",
    response_model=CramcoinAdjustmentHistory,
)
async def get_user_cramcoin_adjustments(
    user_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    _: str = Depends(require_developer),
    developer_service: DeveloperService = Depends(get_developer_service),
) -> dict:
    """Return paginated, read-only adjustment history for an active user."""
    return await developer_service.get_adjustment_history(user_id, limit=limit, skip=skip)


def _chapter_access_outcome_response(record: dict) -> dict:
    outcome = record["outcome"]
    if outcome == "target_unavailable":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active target user not found.")
    if outcome == "chapter_not_found":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chapter not found.")
    if outcome in {"protected_purchased_access", "protected_legacy_access", "protected_unknown_entitlement"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Purchased chapter access cannot be revoked."
                if outcome == "protected_purchased_access"
                else "This access has unknown provenance and is protected from revocation."
            ),
        )
    return record


@router.post(
    "/users/{user_id}/chapter-grants",
    response_model=ChapterAccessAuditRecord,
)
async def grant_user_chapter_access(
    user_id: str,
    request: ChapterAccessMutationRequest,
    developer_user_id: str = Depends(require_developer),
    access_service: DeveloperChapterAccessService = Depends(get_chapter_access_service),
) -> dict:
    record = await access_service.change_access(
        developer_user_id, user_id, request.chapter_id, "grant", request
    )
    return _chapter_access_outcome_response(record)


@router.delete(
    "/users/{user_id}/chapter-grants/{chapter_id}",
    response_model=ChapterAccessAuditRecord,
)
async def revoke_user_chapter_access(
    user_id: str,
    chapter_id: str,
    request: ChapterAccessMutationRequest,
    developer_user_id: str = Depends(require_developer),
    access_service: DeveloperChapterAccessService = Depends(get_chapter_access_service),
) -> dict:
    if request.chapter_id != chapter_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Chapter IDs do not match.")
    record = await access_service.change_access(
        developer_user_id, user_id, chapter_id, "revoke", request
    )
    return _chapter_access_outcome_response(record)


@router.get(
    "/users/{user_id}/chapter-access-history",
    response_model=ChapterAccessAuditHistory,
)
async def get_user_chapter_access_history(
    user_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    _: str = Depends(require_developer),
    access_service: DeveloperChapterAccessService = Depends(get_chapter_access_service),
) -> dict:
    return await access_service.get_history(user_id, limit=limit, skip=skip)
