"""Read-only developer inspection of user profiles and activity histories."""
from datetime import datetime, timezone
import asyncio
import logging
import re

from fastapi import HTTPException
from motor.motor_asyncio import AsyncIOMotorDatabase

from database.db import get_database
from services.balance_history_service import event_key
from utils.developer_auth import get_developer_user_ids

logger = logging.getLogger(__name__)

USER_DIRECTORY_FIELDS = {
    "id": 1, "in_game_name": 1, "email": 1, "email_verified": 1, "created_at": 1, "join_date": 1,
    "is_active": 1, "last_active": 1, "last_login": 1, "cramcoins": 1,
    "level": 1, "total_questions": 1, "correct_answers": 1, "accuracy": 1,
    "level_progression_points": 1, "level_baseline": 1, "level_baseline_points": 1,
    "streak": 1, "best_streak": 1, "total_time": 1,
}
USER_DETAIL_FIELDS = {
    **USER_DIRECTORY_FIELDS,
    "achievements": 1,
    "unlocked_chapters": 1,
    "chapter_entitlements": 1,
    "reward_claim_keys": 1,
}
ACHIEVEMENT_REWARD_IDS = {"first_100", "week_streak", "math_master", "speed_demon"}


def _deletion_protected_user_ids() -> frozenset[str] | None:
    try:
        return get_developer_user_ids()
    except HTTPException:
        # This value only controls visibility in a developer view. If config is
        # unavailable, hide deletion actions; the mutation service also fails closed.
        return None


def _timestamp(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    return None


def _status(value: dict) -> bool:
    # Match the existing authentication/listing behavior for legacy records.
    return value.get("is_active", True) is not False


class DeveloperUserInspectionService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.users = db.users
        self.stats = db.user_stats
        self.attempts = db.quiz_attempts
        self.daily_quests = db.daily_quests
        self.quest_ledger = db.quest_reward_ledger
        self.adjustments = db.developer_cramcoin_adjustments
        self.balance_events = db.cramcoin_balance_events
        self.chapter_access_ledger = db.developer_chapter_access_ledger
        self.subjects = db.subjects
        self.chapters = db.chapters

    async def list_users(
        self,
        limit: int = 50,
        skip: int = 0,
        search: str | None = None,
        is_active: bool | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> dict:
        query = {}
        if is_active is not None:
            # Preserve the existing model default for legacy records without an
            # explicit status while allowing inactive users to be filtered.
            query["is_active"] = {"$ne": False} if is_active else False
        if search:
            escaped = re.escape(search.strip())
            query["$or"] = [
                {"id": {"$regex": f"^{escaped}"}},
                {"in_game_name": {"$regex": f"^{escaped}", "$options": "i"}},
                {"email": {"$regex": f"^{escaped}", "$options": "i"}},
            ]
        sort_fields = {
            # join_date is the canonical registration timestamp in UserProfile.
            "created_at": "join_date",
            "username": "in_game_name",
            "cramcoins": "cramcoins",
        }
        if sort_by not in sort_fields or sort_order not in {"asc", "desc"}:
            raise HTTPException(status_code=422, detail="Unsupported user-directory sort option.")
        direction = -1 if sort_order == "desc" else 1
        total = await self.users.count_documents(query)
        cursor = self.users.find(query, USER_DIRECTORY_FIELDS).sort(sort_fields[sort_by], direction).skip(skip).limit(limit)
        page = await cursor.to_list(length=limit)
        protected_ids = _deletion_protected_user_ids()
        completed_by_user = await self._completed_attempt_counts([item.get("id") for item in page if item.get("id")])
        items = []
        for user in page:
            balance = user.get("cramcoins", 0)
            items.append({
                "id": user.get("id"),
                "deletion_protected": protected_ids is None or user.get("id") in protected_ids,
                "username": user.get("in_game_name"),
                "email": user.get("email"),
                "email_verified": user.get("email_verified", False),
                "created_at": user.get("created_at") or user.get("join_date"),
                "is_active": _status(user),
                "last_active": user.get("last_active"),
                "cramcoins": balance,
                "level": user.get("level"),
                "level_progression_points": user.get("level_progression_points", 0),
                "level_baseline": user.get("level_baseline") or user.get("level", "Novice"),
                "total_completed_quizzes": completed_by_user.get(user.get("id"), 0),
                "total_questions": user.get("total_questions"),
                "correct_answers": user.get("correct_answers"),
            })
        return {"items": items, "limit": limit, "skip": skip, "total": total}

    async def _completed_attempt_counts(self, user_ids: list[str]) -> dict[str, int]:
        if not user_ids:
            return {}
        pipeline = [
            {"$match": {"user_id": {"$in": user_ids}, "is_completed": True}},
            {"$group": {"_id": "$user_id", "count": {"$sum": 1}}},
        ]
        rows = await self.attempts.aggregate(pipeline).to_list(length=len(user_ids))
        return {row["_id"]: row["count"] for row in rows}

    async def _single_user(self, user_id: str, projection: dict | None = None) -> dict:
        user = await self.users.find_one({"id": user_id}, projection or USER_DETAIL_FIELDS)
        if not user:
            raise HTTPException(status_code=404, detail="User not found.")
        return user

    async def _unique_user_stats(self, user_id: str) -> dict:
        docs = await self.stats.find({"user_id": user_id}).limit(2).to_list(length=2)
        if len(docs) > 1:
            return {"available": False, "reason": "Multiple user_stats records exist for this account."}
        if not docs:
            return {"available": False, "reason": "No user_stats record exists for this account."}
        item = docs[0]
        return {key: value for key, value in item.items() if key not in {"_id", "user_id"}} | {"available": True}

    async def _chapter_access(self, user: dict) -> dict:
        entitlements = [item for item in user.get("chapter_entitlements", []) if isinstance(item, dict)]
        unlocked_ids = set(user.get("unlocked_chapters", []))
        explicit_ids = {item.get("chapter_id") for item in entitlements if item.get("chapter_id")}
        chapter_ids = sorted(unlocked_ids | explicit_ids)
        chapters = {}
        if chapter_ids:
            cursor = self.chapters.find({"id": {"$in": chapter_ids}}, {
                "id": 1, "name": 1, "subject_id": 1, "is_active": 1, "is_locked": 1, "unlock_cost": 1,
            })
            chapters = {item["id"]: item async for item in cursor}

        def details(chapter_id: str) -> dict:
            chapter = chapters.get(chapter_id, {})
            return {
                "chapter_id": chapter_id,
                "chapter_name": chapter.get("name"),
                "subject_id": chapter.get("subject_id"),
                "chapter_exists": bool(chapter),
                "is_active": chapter.get("is_active"),
                "is_locked": chapter.get("is_locked"),
                "unlock_cost": chapter.get("unlock_cost"),
            }

        purchase_by_id = {item.get("chapter_id"): item for item in entitlements if item.get("source") == "purchase"}
        grant_by_id = {item.get("chapter_id"): item for item in entitlements if item.get("source") == "developer_grant"}
        purchased = [{**details(cid), "granted_at": purchase_by_id[cid].get("created_at")} for cid in purchase_by_id]
        grants = [{
            **details(cid),
            "granted_at": grant_by_id[cid].get("created_at"),
            "developer_user_id": grant_by_id[cid].get("developer_user_id"),
            "legacy_access_preserved": bool(grant_by_id[cid].get("legacy_access_preserved", False)),
        } for cid in grant_by_id]
        legacy = []
        for cid in sorted(unlocked_ids):
            grant = grant_by_id.get(cid)
            if cid not in purchase_by_id and (not grant or grant.get("legacy_access_preserved")):
                legacy.append({**details(cid), "provenance": "unknown"})
        return {"purchased": purchased, "developer_granted": grants, "legacy_unknown": legacy}

    async def _current_quest_summary(self, user_id: str, user: dict) -> dict:
        today = datetime.now(timezone.utc).date().isoformat()
        records = await self.daily_quests.find({"user_id": user_id, "date": today}).limit(2).to_list(length=2)
        if len(records) > 1:
            return {"date": today, "available": False, "reason": "Multiple daily quest records exist for the current UTC date."}
        if not records:
            return {"date": today, "available": False, "reason": "No daily quest selection exists for the current UTC date."}
        daily = records[0]
        quests = []
        for quest in daily.get("quests", []):
            completed = bool(quest.get("is_completed") or quest.get("current_progress", 0) >= quest.get("target_value", 1))
            quests.append({
                "id": quest.get("id"), "template_id": quest.get("template_id"),
                "title": quest.get("title"), "quest_type": quest.get("quest_type"),
                "current_progress": quest.get("current_progress", 0), "target_value": quest.get("target_value"),
                "is_completed": completed, "is_claimed": bool(quest.get("is_claimed")),
                "claimed_at": quest.get("claimed_at"), "reward_coins": quest.get("reward_coins"),
            })
        pending = sum(1 for quest in quests if quest["is_completed"] and not quest["is_claimed"])
        keyset = set(user.get("reward_claim_keys", []))
        bonus_key = f"daily-bonus:{user_id}:{today}"
        completed_count = sum(1 for quest in quests if quest["is_completed"])
        milestone_claimed = bool(daily.get("milestone_claimed_at") and bonus_key in keyset)
        return {
            "date": today, "available": True,
            "selection_version": daily.get("selection_version", 1),
            "quests": quests,
            "completed_count": completed_count,
            "unclaimed_completed_quest_count": pending,
            "milestone_claimed": milestone_claimed,
            "milestone_eligible": len(quests) == 4 and completed_count == 4 and not milestone_claimed,
            "milestone_claimed_at": daily.get("milestone_claimed_at"),
        }

    async def get_user(self, user_id: str) -> dict:
        user = await self._single_user(user_id)
        protected_ids = _deletion_protected_user_ids()
        stats = await self._unique_user_stats(user_id)
        completed_count = await self.attempts.count_documents({"user_id": user_id, "is_completed": True})
        balance = user.get("cramcoins", 0)
        daily = await self._current_quest_summary(user_id, user)
        reward_cursor = self.quest_ledger.find({"user_id": user_id}).sort("created_at", -1).limit(20)
        recent_reward_records = await reward_cursor.to_list(length=20)
        achievements = [
            {key: achievement.get(key) for key in ("id", "name", "description", "unlocked", "unlock_date")}
            for achievement in user.get("achievements", []) if isinstance(achievement, dict)
        ]
        return {
            "account": {
                "id": user.get("id"), "username": user.get("in_game_name"), "email": user.get("email"),
                "email_verified": user.get("email_verified", False),
                "deletion_protected": protected_ids is None or user.get("id") in protected_ids,
                "created_at": user.get("created_at") or user.get("join_date"), "join_date": user.get("join_date"),
                "is_active": _status(user), "last_active": user.get("last_active"), "last_login": user.get("last_login"),
            },
            "cramcoins": {
                "balance": balance,
                "level_stored": user.get("level"),
                "level_progression_points": user.get("level_progression_points", 0),
                "level_baseline": user.get("level_baseline") or user.get("level", "Novice"),
                "level_baseline_points": user.get("level_baseline_points", user.get("level_progression_points", 0)),
                "experience": {"available": False, "reason": "The current user model has no experience field."},
                "reward_totals_by_source": {"available": False, "reason": "Not all reward sources maintain lifetime totals."},
            },
            "learning_activity": {
                "profile_aggregates": {
                    "total_questions": user.get("total_questions"),
                    "correct_answers": user.get("correct_answers"),
                    "accuracy_percent": user.get("accuracy"),
                    "total_study_time_minutes": user.get("total_time"),
                    "streak": user.get("streak"), "best_streak": user.get("best_streak"),
                },
                "total_completed_quizzes": {"value": completed_count, "source": "count of completed quiz_attempts"},
                "stored_user_stats": stats,
            },
            "chapter_access": await self._chapter_access(user),
            "quests": {
                "current_utc_day": daily,
                "recent_reward_ledger_records": [self._public_quest_ledger(item, user) for item in recent_reward_records],
            },
            "achievements": achievements,
        }

    @staticmethod
    def _public_quest_ledger(record: dict, user: dict) -> dict:
        kind = record.get("kind")
        date = record.get("date")
        quest_id = record.get("quest_id")
        key = f"quest:{record.get('user_id')}:{date}:{quest_id}" if kind == "quest" else f"daily-bonus:{record.get('user_id')}:{date}"
        return {
            "event_type": kind, "date": date, "quest_id": quest_id,
            "amount": record.get("amount"), "created_at": record.get("created_at"),
            "balance_effect_confirmed": bool(record.get("applied") or key in user.get("reward_claim_keys", [])),
            "claim_recorded": bool(record.get("claim_recorded")),
        }

    async def get_quiz_history(self, user_id: str, limit: int = 50, skip: int = 0) -> dict:
        if not await self.users.find_one({"id": user_id}, {"_id": 1}):
            raise HTTPException(status_code=404, detail="User not found.")
        query = {"user_id": user_id}
        total = await self.attempts.count_documents(query)
        cursor = self.attempts.find(query).sort([("completed_at", -1), ("started_at", -1)]).skip(skip).limit(limit)
        attempts = await cursor.to_list(length=limit)
        chapter_ids = {item.get("chapter_id") for item in attempts if item.get("chapter_id")}
        subject_ids = {item.get("subject_id") for item in attempts if item.get("subject_id")}
        chapters = {}
        subjects = {}
        if chapter_ids:
            cursor = self.chapters.find({"id": {"$in": list(chapter_ids)}}, {"id": 1, "name": 1})
            chapters = {item["id"]: item.get("name") async for item in cursor}
        if subject_ids:
            cursor = self.subjects.find({"id": {"$in": list(subject_ids)}}, {"id": 1, "name": 1})
            subjects = {item["id"]: item.get("name") async for item in cursor}
        items = []
        for attempt in attempts:
            snapshots = attempt.get("question_snapshots") or []
            result = attempt.get("result") if attempt.get("is_completed") else None
            items.append({
                "attempt_id": attempt.get("id"), "subject_id": attempt.get("subject_id"),
                "subject_name": subjects.get(attempt.get("subject_id")),
                "chapter_id": attempt.get("chapter_id"), "chapter_name": chapters.get(attempt.get("chapter_id")),
                "started_at": attempt.get("started_at"), "completed_at": attempt.get("completed_at"),
                "status": "completed" if attempt.get("is_completed") else "in_progress",
                "snapshot_status": "snapshot_based" if snapshots else "legacy_no_start_snapshot",
                "snapshot_mode": attempt.get("snapshot_mode"),
                "question_versions": [
                    {"question_id": snap.get("id"), "version": snap.get("version")}
                    for snap in snapshots if isinstance(snap, dict)
                ],
                "result": self._safe_stored_result(result) if result else None,
                "result_status": "stored_historical_result" if result else "no_stored_completed_result",
            })
        return {"items": items, "limit": limit, "skip": skip, "total": total}

    @staticmethod
    def _safe_stored_result(result: dict) -> dict:
        allowed = (
            "id", "attempt_id", "subject_name", "chapter_name", "total_questions", "correct_answers",
            "incorrect_answers", "unanswered_questions", "total_possible_score", "total_score", "accuracy",
            "total_time", "cramcoins_earned", "bonus_coins", "completed_at", "answers",
        )
        return {key: result.get(key) for key in allowed if key in result}

    async def get_cramcoin_history(self, user_id: str, limit: int = 50, skip: int = 0) -> dict:
        user = await self._single_user(user_id, USER_DETAIL_FIELDS)
        candidate_count = skip + limit
        adjustment_query = {"target_user_id": user_id}
        quest_query = {"user_id": user_id, "amount": {"$type": "number"}}
        quiz_query = {"user_id": user_id, "is_completed": True, "result.cramcoins_earned": {"$exists": True}}
        adjustment_cursor = self.adjustments.find(adjustment_query).sort("created_at", -1).limit(candidate_count)
        quest_cursor = self.quest_ledger.find(quest_query).sort("created_at", -1).limit(candidate_count)
        quiz_cursor = self.attempts.find(quiz_query).sort("completed_at", -1).limit(candidate_count)
        adjustments, quest_records, attempts = await asyncio.gather(
            adjustment_cursor.to_list(length=candidate_count),
            quest_cursor.to_list(length=candidate_count),
            quiz_cursor.to_list(length=candidate_count),
        )
        # Quiz reward writes use event_id=f"quiz:{attempt_id}" for idempotency,
        # while source_id is the raw attempt ID. The history writer hashes
        # both independently; do not compare either hash directly to attempt.id.
        quiz_event_ids = [
            event_key(user_id, "quiz_reward", f"quiz:{attempt.get('id')}")
            for attempt in attempts if attempt.get("id")
        ]
        quiz_balance_events = []
        if quiz_event_ids:
            quiz_balance_events = await self.balance_events.find(
                {"_id": {"$in": quiz_event_ids}}
            ).to_list(length=len(quiz_event_ids))
        quiz_events_by_id = {event.get("_id"): event for event in quiz_balance_events}
        adjustment_total, quest_total, quiz_total = await asyncio.gather(
            self.adjustments.count_documents(adjustment_query),
            self.quest_ledger.count_documents(quest_query),
            self.attempts.count_documents(quiz_query),
        )
        events = []
        for record in adjustments:
            events.append({
                "event_id": record.get("adjustment_id"), "event_type": "developer_adjustment",
                "amount_delta": record.get("actual_change"), "occurred_at": record.get("created_at"),
                "source_reference": record.get("adjustment_id"), "reason": record.get("reason"),
                "previous_balance": record.get("previous_balance"), "resulting_balance": record.get("new_balance"),
                "evidence": "append_only_developer_adjustment_ledger", "balance_effect_confirmed": True,
            })
        for record in quest_records:
            amount = record.get("amount")
            if not isinstance(amount, int):
                continue
            item = self._public_quest_ledger(record, user)
            kind = record.get("kind")
            events.append({
                "event_id": record.get("_id"), "event_type": (
                    "daily_milestone_reward" if kind == "daily_milestone"
                    else "daily_quest_reward" if kind == "quest"
                    else kind
                ),
                "amount_delta": amount, "occurred_at": record.get("created_at"),
                "source_reference": record.get("reward_id") or record.get("quest_id") or record.get("date"), "reason": None,
                "previous_balance": record.get("previous_balance"), "resulting_balance": record.get("resulting_balance"),
                "evidence": "quest_reward_ledger", "balance_effect_confirmed": item["balance_effect_confirmed"],
            })
        for attempt in attempts:
            result = attempt.get("result") or {}
            base = result.get("cramcoins_earned")
            bonus = result.get("bonus_coins", 0)
            if isinstance(base, int) and not isinstance(base, bool) and isinstance(bonus, int) and not isinstance(bonus, bool):
                attempt_id = attempt.get("id")
                balance_event = quiz_events_by_id.get(
                    event_key(user_id, "quiz_reward", f"quiz:{attempt_id}")
                ) if attempt_id else None
                expected_source = event_key(user_id, "quiz_reward", attempt_id) if attempt_id else None
                expected_delta = base + bonus
                valid_balance_event = bool(
                    balance_event
                    and balance_event.get("user_id") == user_id
                    and balance_event.get("event_type") == "quiz_reward"
                    and balance_event.get("source_id") == expected_source
                    and isinstance(balance_event.get("before_balance"), int)
                    and not isinstance(balance_event.get("before_balance"), bool)
                    and balance_event.get("before_balance") >= 0
                    and isinstance(balance_event.get("after_balance"), int)
                    and not isinstance(balance_event.get("after_balance"), bool)
                    and balance_event.get("after_balance") >= 0
                    and isinstance(balance_event.get("delta"), int)
                    and not isinstance(balance_event.get("delta"), bool)
                    and balance_event.get("delta") == expected_delta
                    and balance_event.get("after_balance") - balance_event.get("before_balance") == balance_event.get("delta")
                    and isinstance(balance_event.get("revision"), int)
                    and not isinstance(balance_event.get("revision"), bool)
                    and balance_event.get("revision") > 0
                    and isinstance(balance_event.get("occurred_at"), datetime)
                )
                events.append({
                    "event_id": attempt_id, "event_type": "quiz_reward_from_stored_result",
                    "amount_delta": expected_delta,
                    "occurred_at": balance_event.get("occurred_at") if valid_balance_event else result.get("completed_at") or attempt.get("completed_at"),
                    "source_reference": attempt_id, "reason": None,
                    "previous_balance": balance_event.get("before_balance") if valid_balance_event else None,
                    "resulting_balance": balance_event.get("after_balance") if valid_balance_event else None,
                    "balance_revision": balance_event.get("revision") if valid_balance_event else None,
                    "evidence": "transactional_quiz_balance_event" if valid_balance_event else "completed_attempt_result_only; no matching per-quiz balance ledger",
                    "balance_effect_confirmed": valid_balance_event,
                    "components": {"base_reward": base, "accuracy_bonus": bonus},
                })
        for achievement in user.get("achievements", []):
            if isinstance(achievement, dict) and achievement.get("unlocked") and achievement.get("id") in ACHIEVEMENT_REWARD_IDS:
                events.append({
                    "event_id": achievement.get("id"), "event_type": "achievement_reward_unledgered",
                    "amount_delta": None, "occurred_at": achievement.get("unlock_date"),
                    "source_reference": achievement.get("id"), "reason": None,
                    "previous_balance": None, "resulting_balance": None,
                    "evidence": "achievement state exists; credited amount is not recorded per event",
                    "balance_effect_confirmed": False,
                })
        for entitlement in user.get("chapter_entitlements", []):
            if isinstance(entitlement, dict) and entitlement.get("source") == "purchase":
                events.append({
                    "event_id": entitlement.get("entitlement_id"), "event_type": "chapter_purchase_entitlement",
                    "amount_delta": None, "occurred_at": entitlement.get("created_at"),
                    "source_reference": entitlement.get("chapter_id"), "reason": None,
                    "previous_balance": None, "resulting_balance": None,
                    "evidence": "purchase entitlement only; historical price and balance delta are not stored",
                    "balance_effect_confirmed": False,
                })
        events.sort(key=lambda item: _timestamp(item.get("occurred_at")) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        return {
            "items": events[skip:skip + limit], "limit": limit, "skip": skip,
            "total_returnable_events": adjustment_total + quest_total + quiz_total
                + sum(1 for item in user.get("achievements", []) if isinstance(item, dict) and item.get("unlocked") and item.get("id") in ACHIEVEMENT_REWARD_IDS)
                + sum(1 for item in user.get("chapter_entitlements", []) if isinstance(item, dict) and item.get("source") == "purchase"),
            "current_balance": user.get("cramcoins", 0),
            "history_completeness": {
                "complete_balance_ledger": False,
                "ledger_backed_sources": ["developer_adjustment", "quest_reward", "daily_milestone", "leaderboard_reward", "quiz rewards with matching balance events"],
                "partial_or_unledgered_sources": ["legacy quiz rewards without matching balance events", "achievement rewards", "chapter purchase amounts"],
                "note": "Quiz rewards are balance-confirmed only when a matching transactional balance event exists; other historical sources may not establish a complete balance timeline.",
            },
        }


async def get_developer_user_inspection_service() -> DeveloperUserInspectionService:
    db = await get_database()
    return DeveloperUserInspectionService(db)
