from fastapi import APIRouter, Depends, HTTPException, Query, status
import logging
from typing import List
from models.quiz import (
    Subject, Chapter, QuizStartResponse, QuizSubmission,
    QuizResult
)
from services.quiz_service import QuizService, get_quiz_service
from services.user_service import ChapterUnlockError, UserService, get_user_service
from utils.auth import get_current_user_id

router = APIRouter()
logger = logging.getLogger(__name__)

@router.get("/subjects", response_model=List[Subject])
async def get_subjects(
    quiz_service: QuizService = Depends(get_quiz_service)
):
    """Get all subjects."""
    return await quiz_service.get_subjects()

@router.get("/subjects/{subject_id}/chapters", response_model=List[Chapter])
async def get_chapters(
    subject_id: str,
    quiz_service: QuizService = Depends(get_quiz_service)
):
    """Get chapters for a subject."""
    return await quiz_service.get_chapters_by_subject(subject_id)

@router.get("/questions/{subject_id}/{chapter_id}", response_model=QuizStartResponse)
async def get_quiz_questions(
    subject_id: str,
    chapter_id: str,
    limit: int = Query(default=10, ge=1, le=50),
    current_user_id: str = Depends(get_current_user_id),
    quiz_service: QuizService = Depends(get_quiz_service)
):
    """Validate chapter entitlement, create an attempt and return safe question data."""
    return await quiz_service.start_quiz(current_user_id, subject_id, chapter_id, limit)

@router.post("/submit", response_model=QuizResult)
async def submit_quiz(
    submission: QuizSubmission,
    current_user_id: str = Depends(get_current_user_id),
    quiz_service: QuizService = Depends(get_quiz_service),
    user_service: UserService = Depends(get_user_service)
):
    """Submit quiz answers and get results."""
    try:
        result = await quiz_service.submit_quiz(current_user_id, submission)
        
        # Update user stats without changing the existing score/bonus amounts.
        try:
            stats_updated = await user_service.update_user_stats(
                current_user_id,
                result.correct_answers,
                result.total_questions,
                result.total_time,
                result.cramcoins_earned + result.bonus_coins,
                source_id=result.attempt_id,
            )
            if not stats_updated:
                raise RuntimeError("User statistics update did not match an active user")
        except Exception as error:
            logger.error("Quiz result was saved but profile statistics could not be updated")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Quiz completed, but profile statistics could not be updated. The attempt cannot be resubmitted.",
            ) from error
        
        # Quiz completion stores a durable pending event. Progress writes are
        # idempotent and can be recovered on a later daily-quests read/retry.
        try:
            await quiz_service.process_pending_quest_events(current_user_id)
        except Exception as error:
            logger.error("Daily quest progress could not be applied for completed quiz")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Quiz completed, but daily quest progress could not be updated. Retry by loading daily quests.",
            ) from error
        
        return result
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to process quiz submission"
        )

@router.get("/daily-quests")
async def get_daily_quests(
    current_user_id: str = Depends(get_current_user_id),
    quiz_service: QuizService = Depends(get_quiz_service)
):
    """Get daily quests for current user."""
    return await quiz_service.get_daily_quests(current_user_id)

@router.post("/unlock-chapter/{chapter_id}", response_model=dict)
async def unlock_chapter(
    chapter_id: str,
    current_user_id: str = Depends(get_current_user_id),
    user_service: UserService = Depends(get_user_service)
):
    """Unlock a chapter by spending Cramcoins."""
    try:
        purchase = await user_service.unlock_chapter(current_user_id, chapter_id)
    except ChapterUnlockError as error:
        if error.outcome_uncertain:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Chapter purchase outcome could not be confirmed. Refresh your profile before trying again.",
            ) from None
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Chapter purchase could not be processed because a database operation failed.",
        ) from None

    outcome = purchase.get("status")
    if outcome == "insufficient_balance":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Insufficient Cramcoins to unlock this chapter.",
        )
    if outcome == "chapter_unavailable":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chapter is unavailable for purchase.",
        )
    if outcome == "user_unavailable":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User is unavailable for chapter purchase.",
        )
    if outcome != "success" or not isinstance(purchase.get("balance"), int):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Chapter purchase outcome could not be confirmed. Refresh your profile before trying again.",
        )

    return {
        "message": "Chapter unlocked successfully",
        "chapter_id": chapter_id,
        "balance": purchase["balance"],
    }

@router.get("/chapter-access/{chapter_id}", response_model=dict)
async def check_chapter_access(
    chapter_id: str,
    current_user_id: str = Depends(get_current_user_id),
    user_service: UserService = Depends(get_user_service)
):
    """Check if user can access a chapter."""
    can_access = await user_service.can_access_chapter(current_user_id, chapter_id)
    
    return {"can_access": can_access, "chapter_id": chapter_id}

@router.post("/quest-progress/{quest_type}", response_model=dict)
async def update_quest_progress(
    quest_type: str,
    progress: int = 1,
    current_user_id: str = Depends(get_current_user_id),
    quiz_service: QuizService = Depends(get_quiz_service)
):
    """Deprecated: quest progress is derived only from completed quiz events."""
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Quest progress is calculated from successfully submitted quizzes",
    )

@router.post("/daily-quests/bonus/claim", response_model=dict)
async def claim_daily_bonus(
    current_user_id: str = Depends(get_current_user_id),
    quiz_service: QuizService = Depends(get_quiz_service),
):
    """Claim the separate four-quest daily milestone reward once."""
    return await quiz_service.claim_daily_bonus(current_user_id)

@router.post("/daily-quests/{quest_id}/claim", response_model=dict)
async def claim_daily_quest(
    quest_id: str,
    current_user_id: str = Depends(get_current_user_id),
    quiz_service: QuizService = Depends(get_quiz_service),
):
    """Claim a completed daily quest reward once."""
    return await quiz_service.claim_daily_quest(current_user_id, quest_id)
