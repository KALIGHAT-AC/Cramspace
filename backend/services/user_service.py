from typing import Optional, List
from datetime import datetime, timedelta
from motor.motor_asyncio import AsyncIOMotorDatabase
from models.user import UserCreate, UserProfile, UserResponse, UserStats, LeaderboardEntry, Achievement
from utils.auth import hash_password, verify_password, format_time_duration
from utils.email_normalization import legacy_email_match, normalize_email
from utils.progression import progression_award_state
from database.db import get_database
from fastapi import HTTPException, status
import logging
import uuid
from services.balance_history_service import (
    BalanceHistoryService, BalanceHistoryUnavailable, run_required_transaction,
)

logger = logging.getLogger(__name__)


class ChapterUnlockError(Exception):
    """A database failure while processing a chapter purchase."""

    def __init__(self, message: str, outcome_uncertain: bool = False):
        super().__init__(message)
        self.outcome_uncertain = outcome_uncertain


class UserService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.users_collection = db.users
        self.user_stats_collection = db.user_stats

    async def create_user(
        self,
        user_data: UserCreate,
        *,
        session=None,
        email_verified: bool = False,
        pre_hashed_password: Optional[str] = None,
    ) -> UserProfile:
        """Create a new user account."""
        if session is None:
            raise BalanceHistoryUnavailable("Account creation requires a transaction for balance history.")
        session_options = {"session": session} if session is not None else {}
        canonical_email = normalize_email(user_data.email)
        # Prefer the indexed key for current records; case-insensitive fallback
        # preserves compatibility with pre-normalization records without a data
        # migration. The unique partial index arbitrates concurrent new creates.
        existing_email = await self.users_collection.find_one(
            {"normalized_email": canonical_email}, **session_options
        )
        if not existing_email:
            existing_email = await self.users_collection.find_one(
                legacy_email_match(canonical_email), **session_options
            )
        if existing_email:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email already registered"
            )
        
        existing_name = await self.users_collection.find_one({"in_game_name": user_data.in_game_name}, **session_options)
        if existing_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="In Game Name already taken"
            )
        
        user_profile = UserProfile(
            email=canonical_email,
            normalized_email=canonical_email,
            in_game_name=user_data.in_game_name,
            password_hash=pre_hashed_password or hash_password(user_data.password),
            email_verified=email_verified,
            level_baseline="Novice",
            level_baseline_points=0,
        )
        
        # Note: user_profile.id is already set by Pydantic default (UUID)
        # We keep using that UUID as the user's ID, not the MongoDB _id
        await self.users_collection.insert_one(user_profile.dict(), **session_options)
        
        user_stats = UserStats(user_id=user_profile.id)
        await self.user_stats_collection.insert_one(user_stats.dict(), **session_options)
        await BalanceHistoryService(self.db).create_user_baseline(user_profile.model_dump(), session)
        
        return user_profile

    async def authenticate_user(self, email: str, password: str) -> Optional[UserProfile]:
        """Authenticate user with email and password."""
        canonical_email = normalize_email(email)
        user_doc = await self.users_collection.find_one({
            "normalized_email": canonical_email, "is_active": True,
        })
        if not user_doc:
            user_doc = await self.users_collection.find_one({
                **legacy_email_match(canonical_email), "is_active": True,
            })
        if not user_doc:
            return None
        
        user = UserProfile(**user_doc)
        if not verify_password(password, user.password_hash):
            return None
        
        await self.users_collection.update_one(
            {"_id": user_doc["_id"]},
            {"$set": {"last_login": datetime.utcnow(), "last_active": datetime.utcnow()}}
        )
        
        return user

    async def get_user_by_id(self, user_id: str) -> Optional[UserProfile]:
        """Get user by ID."""
        user_doc = await self.users_collection.find_one({"id": user_id, "is_active": True})
        if user_doc:
            return UserProfile(**user_doc)
        return None

    async def set_profile_picture(self, user_id: str, image_url: str) -> bool:
        result = await self.users_collection.update_one(
            {"id": user_id, "is_active": True},
            {"$set": {"profile_picture_url": image_url, "updated_at": datetime.utcnow()}},
        )
        return getattr(result, "matched_count", 0) == 1

    async def remove_profile_picture(self, user_id: str) -> bool:
        result = await self.users_collection.update_one(
            {"id": user_id, "is_active": True},
            {"$unset": {"profile_picture_url": ""}, "$set": {"updated_at": datetime.utcnow()}},
        )
        return getattr(result, "matched_count", 0) == 1

    async def get_user_response(self, user_id: str) -> Optional[UserResponse]:
        """Get user response data (without sensitive info)."""
        user = await self.get_user_by_id(user_id)
        if not user:
            return None
        
        return UserResponse(
            id=user.id,
            email=user.email,
            profile_picture_url=user.profile_picture_url,
            email_verified=user.email_verified,
            in_game_name=user.in_game_name,
            cramcoins=user.cramcoins,
            level=user.level,
            level_progression_points=user.level_progression_points,
            level_baseline=user.level_baseline or user.level,
            level_baseline_points=(
                user.level_baseline_points
                if user.level_baseline_points is not None
                else user.level_progression_points
            ),
            total_questions=user.total_questions,
            correct_answers=user.correct_answers,
            accuracy=user.accuracy,
            streak=user.streak,
            best_streak=user.best_streak,
            total_time=format_time_duration(user.total_time),
            join_date=user.join_date.strftime("%Y-%m-%d"),
            last_login=user.last_login.strftime("%Y-%m-%d %H:%M") if user.last_login else None,
            achievements=user.achievements,
            unlocked_chapters=user.unlocked_chapters,
        )

    async def update_user_stats(self, user_id: str, correct_answers: int, total_questions: int,
                              time_spent: int, coins_earned: int, source_id: Optional[str] = None) -> bool:
        """Update user statistics after quiz completion."""
        try:
            event_id = f"quiz:{source_id or uuid.uuid4()}"
            async def transaction_body(session):
                user = await self.users_collection.find_one(
                    {"id": user_id, "is_active": True}, session=session
                )
                if not user:
                    raise RuntimeError("Active user was not found while recording quiz statistics")

                old_total_questions = user.get("total_questions", 0)
                old_correct_answers = user.get("correct_answers", 0)
                old_total_time = user.get("total_time", 0)
                new_total_questions = old_total_questions + total_questions
                new_correct_answers = old_correct_answers + correct_answers
                new_accuracy = (new_correct_answers / new_total_questions * 100) if new_total_questions > 0 else 0
                new_total_time = old_total_time + (time_spent // 60)
                new_streak = user.get("streak", 0) + 1 if correct_answers / total_questions >= 0.6 else 0
                progression = progression_award_state(user, coins_earned)
                now = datetime.utcnow()
                result = await BalanceHistoryService(self.db).apply_balance_change(
                    session=session,
                    user_id=user_id,
                    event_id=event_id,
                    event_type="quiz_reward",
                    source_id=source_id or event_id,
                    delta=coins_earned,
                    extra_update={
                        "$set": {
                            "total_questions": new_total_questions,
                            "correct_answers": new_correct_answers,
                            "accuracy": round(new_accuracy, 2),
                            "total_time": new_total_time,
                            "streak": new_streak,
                            "best_streak": max(user.get("best_streak", 0), new_streak),
                            "last_active": now,
                            "updated_at": now,
                            "level": progression["level"],
                            "level_baseline": progression["level_baseline"],
                            "level_baseline_points": progression["level_baseline_points"],
                        },
                        "$inc": {"level_progression_points": coins_earned},
                    },
                )
                return True
            return await run_required_transaction(self.db, transaction_body)
        except Exception:
            # Keep the failure visible to the quiz route; a persisted attempt
            # with stale aggregates must not be reported as fully successful.
            logger.exception("Failed to update quiz statistics and progression")
            raise

    async def get_leaderboard(self, limit: int = 50, skip: int = 0, session=None) -> List[LeaderboardEntry]:
        """Get global leaderboard."""
        cursor = self.users_collection.find(
            {"is_active": True},
            {"id": 1, "in_game_name": 1, "cramcoins": 1, "level": 1, "streak": 1,
             "accuracy": 1, "total_questions": 1, "profile_picture_url": 1},
            **({"session": session} if session is not None else {}),
        # The existing descending balance index naturally orders equal balances
        # by MongoDB _id. Make that tie order explicit so historical snapshots
        # and live responses remain deterministic and aligned.
        ).sort([("cramcoins", -1), ("_id", 1)]).skip(skip).limit(limit)
        
        leaderboard = []
        rank = skip + 1
        
        async for user_doc in cursor:
            entry = LeaderboardEntry(
                rank=rank,
                user_id=user_doc["id"],
                in_game_name=user_doc["in_game_name"],
                cramcoins=user_doc["cramcoins"],
                level=user_doc["level"],
                streak=user_doc["streak"],
                accuracy=user_doc["accuracy"],
                total_questions=user_doc["total_questions"],
                profile_picture_url=user_doc.get("profile_picture_url"),
            )
            leaderboard.append(entry)
            rank += 1
        
        return leaderboard

    async def get_user_rank(self, user_id: str) -> Optional[int]:
        """Get user's current rank in leaderboard."""
        user = await self.get_user_by_id(user_id)
        if not user:
            return None
        
        higher_ranked_count = await self.users_collection.count_documents({
            "cramcoins": {"$gt": user.cramcoins},
            "is_active": True
        })
        
        return higher_ranked_count + 1

    async def _reconcile_chapter_unlock(self, user_query: dict, chapter_id: str) -> dict:
        """Resolve a possibly committed purchase using reads only."""
        try:
            latest_user = await self.users_collection.find_one(
                user_query, {"cramcoins": 1, "unlocked_chapters": 1}
            )
        except Exception:
            logger.error("Chapter purchase outcome could not be reconciled")
            raise ChapterUnlockError(
                "Chapter purchase outcome could not be confirmed", outcome_uncertain=True
            ) from None

        latest_balance = (latest_user or {}).get("cramcoins")
        if (
            latest_user
            and chapter_id in latest_user.get("unlocked_chapters", [])
            and isinstance(latest_balance, int)
            and not isinstance(latest_balance, bool)
        ):
            return {"status": "success", "balance": latest_balance, "already_unlocked": True}
        raise ChapterUnlockError(
            "Chapter purchase outcome could not be confirmed", outcome_uncertain=True
        ) from None

    async def unlock_chapter(self, user_id: str, chapter_id: str) -> dict:
        """Unlock a chapter atomically and return its authoritative balance."""
        try:
            from services.quiz_service import get_quiz_service
            quiz_service = await get_quiz_service()
            chapter_doc = await quiz_service.chapters_collection.find_one({"id": chapter_id})
            subject_doc = await quiz_service.subjects_collection.find_one({
                "id": chapter_doc.get("subject_id") if chapter_doc else None,
                "is_active": True,
            })
        except Exception:
            logger.error("Chapter purchase failed before the balance update")
            raise ChapterUnlockError("Chapter purchase could not be processed") from None

        if (not chapter_doc or chapter_doc.get("is_active", True) is False
                or not subject_doc):
            return {"status": "chapter_unavailable"}

        if not chapter_doc.get("is_locked", False):
            # A previously purchased chapter remains an idempotent success if
            # global configuration later makes the chapter free.
            try:
                free_chapter_user = await self.users_collection.find_one(
                    {"id": user_id, "is_active": True},
                    {"cramcoins": 1, "unlocked_chapters": 1},
                )
            except Exception:
                logger.error("Chapter purchase could not verify an existing entitlement")
                raise ChapterUnlockError("Chapter purchase could not be processed") from None
            if not free_chapter_user:
                return {"status": "user_unavailable"}
            free_balance = free_chapter_user.get("cramcoins")
            if chapter_id in free_chapter_user.get("unlocked_chapters", []):
                if isinstance(free_balance, int) and not isinstance(free_balance, bool):
                    return {"status": "success", "balance": free_balance, "already_unlocked": True}
                raise ChapterUnlockError("Chapter purchase could not be processed")
            return {"status": "chapter_unavailable"}

        unlock_cost = chapter_doc.get("unlock_cost", 0)
        if not isinstance(unlock_cost, int) or isinstance(unlock_cost, bool) or unlock_cost < 0:
            logger.error("Chapter purchase encountered invalid chapter pricing")
            return {"status": "chapter_unavailable"}

        user_query = {"id": user_id, "is_active": True}
        event_id = f"chapter-purchase:{user_id}:{chapter_id}"
        try:
            async def transaction_body(session):
                user = await self.users_collection.find_one(user_query, session=session)
                if not user:
                    return {"status": "user_unavailable"}
                if chapter_id in user.get("unlocked_chapters", []):
                    return {"status": "success", "balance": user.get("cramcoins", 0), "already_unlocked": True}
                balance = user.get("cramcoins", 0)
                if not isinstance(balance, int) or isinstance(balance, bool) or balance < unlock_cost:
                    return {"status": "insufficient_balance"}
                event = await BalanceHistoryService(self.db).apply_balance_change(
                    session=session,
                    user_id=user_id,
                    event_id=event_id,
                    event_type="chapter_purchase",
                    source_id=chapter_id,
                    delta=-unlock_cost,
                    extra_update={
                        "$addToSet": {
                            "unlocked_chapters": chapter_id,
                            "chapter_entitlements": {
                                "entitlement_id": str(uuid.uuid4()),
                                "chapter_id": chapter_id,
                                "source": "purchase",
                                "created_at": datetime.utcnow(),
                                "legacy_access_preserved": False,
                            },
                        },
                        "$set": {"updated_at": datetime.utcnow()},
                    },
                )
                updated_user = event.get("user")
                if updated_user is None:
                    updated_user = await self.users_collection.find_one(user_query, session=session)
                return {"status": "success", "balance": updated_user["cramcoins"], "already_unlocked": False}

            purchase = await run_required_transaction(self.db, transaction_body)
        except Exception:
            # The server may have applied the atomic update before the driver
            # received an error. Reconciliation is read-only and never retries
            # the deduction.
            logger.error("Chapter purchase update failed; checking stored entitlement")
            return await self._reconcile_chapter_unlock(user_query, chapter_id)

        return purchase

    async def can_access_chapter(self, user_id: str, chapter_id: str) -> bool:
        """Check if user can access a chapter (either unlocked or free)."""
        try:
            from services.quiz_service import get_quiz_service
            quiz_service = await get_quiz_service()
            
            chapter_doc = await quiz_service.chapters_collection.find_one({"id": chapter_id})
            if not chapter_doc:
                return False

            subject_doc = await quiz_service.subjects_collection.find_one({
                "id": chapter_doc.get("subject_id"), "is_active": True,
            })
            if not subject_doc or chapter_doc.get("is_active", True) is False:
                return False
            
            if not chapter_doc.get("is_locked", False):
                return True
            
            user = await self.get_user_by_id(user_id)
            if not user:
                return False
            
            return chapter_id in user.unlocked_chapters or any(
                entitlement.chapter_id == chapter_id
                and entitlement.source in {"purchase", "developer_grant"}
                for entitlement in user.chapter_entitlements
            )
            
        except Exception:
            print("Error checking chapter access")
            return False

    async def unlock_achievement(self, user_id: str, achievement_id: str) -> bool:
        """Unlock an achievement for a user."""
        achievements_data = {
            "first_100": {"name": "Century Club", "description": "Answer 100 questions correctly", "coins": 100},
            "week_streak": {"name": "Week Warrior", "description": "Maintain 7-day streak", "coins": 150},
            "math_master": {"name": "Math Master", "description": "Complete all Math chapters", "coins": 200},
            "speed_demon": {"name": "Speed Demon", "description": "Answer 10 questions in under 2 minutes", "coins": 50}
        }
        
        if achievement_id not in achievements_data:
            return False
        
        achievement_data = achievements_data[achievement_id]
        new_achievement = Achievement(
            id=achievement_id,
            name=achievement_data["name"],
            description=achievement_data["description"],
            unlocked=True,
            unlock_date=datetime.utcnow()
        )
        
        async def transaction_body(session):
            user = await self.users_collection.find_one(
                {"id": user_id, "is_active": True}, session=session
            )
            if not user:
                return False
            if any(
                isinstance(item, dict) and item.get("id") == achievement_id and item.get("unlocked")
                for item in user.get("achievements", [])
            ):
                return False
            progression = progression_award_state(user, achievement_data["coins"])
            await BalanceHistoryService(self.db).apply_balance_change(
                session=session,
                user_id=user_id,
                event_id=f"achievement:{user_id}:{achievement_id}",
                event_type="achievement_reward",
                source_id=achievement_id,
                delta=achievement_data["coins"],
                extra_update={
                    "$push": {"achievements": new_achievement.model_dump()},
                    "$inc": {"level_progression_points": achievement_data["coins"]},
                    "$set": {
                        "level": progression["level"],
                        "level_baseline": progression["level_baseline"],
                        "level_baseline_points": progression["level_baseline_points"],
                        "updated_at": datetime.utcnow(),
                    },
                },
            )
            return True

        return await run_required_transaction(self.db, transaction_body)

async def get_user_service() -> UserService:
    db = await get_database()
    return UserService(db)
