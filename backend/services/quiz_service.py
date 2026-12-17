from typing import List, Optional, Dict
from datetime import datetime, timedelta, timezone
from motor.motor_asyncio import AsyncIOMotorDatabase
from models.quiz import (
    QuestionResponse, QuizAttempt,
    QuizSubmission, QuizResult, Subject, Chapter, DailyQuest, UserDailyQuests
)
from database.db import get_database
from fastapi import HTTPException, status
from pymongo.errors import DuplicateKeyError
from utils.progression import progression_award_state
from services.balance_history_service import BalanceHistoryService, run_required_transaction
import random
import uuid
import logging
import copy

logger = logging.getLogger(__name__)

DAILY_QUEST_COUNT = 4
DAILY_MILESTONE_REWARD = 100
SUPPORTED_QUEST_TYPES = {
    "correct_questions", "qualifying_streak", "perfect_chapter", "accuracy_80",
    "quiz_count", "question_count", "perfect_quiz", "different_subjects",
}
QUEST_TEMPLATES = (
    {"template_id": "correct_questions_5", "title": "Get 5 questions correct", "description": "Answer five questions correctly across completed quizzes.", "quest_type": "correct_questions", "target_value": 5, "reward_coins": 50, "config": {"event": "quiz_submitted", "field": "correct_answers"}},
    {"template_id": "qualifying_streak_1", "title": "Pass a qualifying quiz", "description": "Complete one quiz with at least 60% accuracy.", "quest_type": "qualifying_streak", "target_value": 1, "reward_coins": 25, "config": {"minimum_accuracy": 60}},
    {"template_id": "perfect_chapter_1", "title": "Complete a chapter perfectly", "description": "Complete a chapter quiz with 100% accuracy.", "quest_type": "perfect_chapter", "target_value": 1, "reward_coins": 100, "config": {"minimum_accuracy": 100}},
    {"template_id": "accuracy_80_1", "title": "Achieve 80% accuracy", "description": "Score at least 80% accuracy in a completed quiz.", "quest_type": "accuracy_80", "target_value": 1, "reward_coins": 75, "config": {"minimum_accuracy": 80}},
    {"template_id": "complete_quizzes_3", "title": "Complete 3 quizzes", "description": "Submit three quizzes successfully.", "quest_type": "quiz_count", "target_value": 3, "reward_coins": 60, "config": {"event": "quiz_submitted"}},
    {"template_id": "answer_questions_20", "title": "Answer 20 questions", "description": "Submit answers for twenty quiz questions.", "quest_type": "question_count", "target_value": 20, "reward_coins": 40, "config": {"event": "quiz_submitted", "field": "total_questions"}},
    {"template_id": "perfect_quiz_1", "title": "Score 100% in a quiz", "description": "Answer every question correctly in one quiz.", "quest_type": "perfect_quiz", "target_value": 1, "reward_coins": 75, "config": {"minimum_accuracy": 100}},
    {"template_id": "different_subjects_3", "title": "Study 3 subjects", "description": "Complete quizzes in three different subjects.", "quest_type": "different_subjects", "target_value": 3, "reward_coins": 100, "config": {"distinct_by": "subject_id"}},
)

class QuizService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.questions_collection = db.questions
        self.subjects_collection = db.subjects
        self.chapters_collection = db.chapters
        self.users_collection = db.users
        self.quiz_attempts_collection = db.quiz_attempts
        self.daily_quests_collection = db.daily_quests
        self.quest_templates_collection = getattr(db, "quest_templates", None)
        self.quest_reward_ledger_collection = getattr(db, "quest_reward_ledger", None)

    async def get_subjects(self) -> List[Subject]:
        """Get all active subjects."""
        cursor = self.subjects_collection.find({"is_active": True}).sort("name", 1)
        subjects = []
        async for subject_doc in cursor:
            subject = Subject(**subject_doc)
            subjects.append(subject)
        return subjects

    async def get_chapters_by_subject(self, subject_id: str) -> List[Chapter]:
        """Get chapters for a specific subject."""
        subject = await self.subjects_collection.find_one({"id": subject_id, "is_active": True})
        if not subject:
            return []
        cursor = self.chapters_collection.find(
            {"subject_id": subject_id, "is_active": True}
        ).sort("order_index", 1)
        
        chapters = []
        async for chapter_doc in cursor:
            chapter = Chapter(**chapter_doc)
            chapters.append(chapter)
        return chapters

    async def start_quiz(self, user_id: str, subject_id: str, chapter_id: str, limit: int = 10) -> dict:
        """Validate access and create an attempt with its display-only question list."""
        subject_doc = await self.subjects_collection.find_one({"id": subject_id, "is_active": True})
        chapter_doc = await self.chapters_collection.find_one({
            "id": chapter_id, "subject_id": subject_id, "is_active": True
        })
        if not subject_doc or not chapter_doc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subject or chapter not found")

        user_doc = await self.users_collection.find_one({"id": user_id, "is_active": True})
        if not user_doc:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User is not active")
        explicit_entitlement = chapter_id in user_doc.get("unlocked_chapters", []) or any(
            entitlement.get("chapter_id") == chapter_id
            and entitlement.get("source") in {"purchase", "developer_grant"}
            for entitlement in user_doc.get("chapter_entitlements", [])
            if isinstance(entitlement, dict)
        )
        if chapter_doc.get("is_locked", False) and not explicit_entitlement:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Chapter access is locked")

        cursor = self.questions_collection.find({
            "subject_id": subject_id,
            "chapter_id": chapter_id,
            "is_active": True
        })
        
        all_questions = await cursor.to_list(length=None)
        
        if not all_questions:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No questions found for this chapter")
        
        # Randomly select questions (up to limit)
        selected_questions = random.sample(
            all_questions, 
            min(limit, len(all_questions))
        )
        
        # Persist full start-time grading snapshots on the attempt while returning
        # only the display-safe response model to the student.
        question_snapshots = [self._question_snapshot(q_doc) for q_doc in selected_questions]
        quiz_questions = []
        for q_doc in selected_questions:
            quiz_question = QuestionResponse(
                id=q_doc["id"],
                question=q_doc["question"],
                options=q_doc["options"],
                points=q_doc["points"],
                time_limit=q_doc["time_limit"],
                difficulty=q_doc["difficulty"],
                image_url=q_doc.get("image_url"),
            )
            quiz_questions.append(quiz_question)
        
        question_ids = [q.id for q in quiz_questions]
        attempt = await self.create_quiz_attempt(
            user_id, subject_id, chapter_id, question_ids, question_snapshots
        )
        return {
            "attempt_id": attempt.id,
            "subject_id": subject_id,
            "chapter_id": chapter_id,
            "questions": quiz_questions,
        }

    @staticmethod
    def _question_snapshot(question: dict) -> dict:
        """Return the immutable server-side question/grading context for an attempt."""
        return {
            "id": question["id"],
            "version": question.get("version", 1),
            "subject_id": question["subject_id"],
            "chapter_id": question["chapter_id"],
            "question": question["question"],
            "options": copy.deepcopy(question["options"]),
            "correct_answer": question.get("correct_answer"),
            "points": question["points"],
            "time_limit": question["time_limit"],
            "difficulty": question["difficulty"],
            "explanation": question.get("explanation"),
            "image_url": question.get("image_url"),
        }

    async def create_quiz_attempt(
        self,
        user_id: str,
        subject_id: str,
        chapter_id: str,
        questions: List[str],
        question_snapshots: Optional[List[dict]] = None,
    ) -> QuizAttempt:
        """Create a new quiz attempt."""
        quiz_attempt = QuizAttempt(
            user_id=user_id,
            subject_id=subject_id,
            chapter_id=chapter_id,
            questions=questions,
            question_snapshots=question_snapshots or [],
            snapshot_mode="start_snapshot" if question_snapshots else None,
            total_questions=len(questions)
        )
        
        await self.quiz_attempts_collection.insert_one(quiz_attempt.dict())
        return quiz_attempt

    async def submit_quiz(self, user_id: str, submission: QuizSubmission) -> QuizResult:
        """Process quiz submission and calculate results."""
        attempt_doc = await self.quiz_attempts_collection.find_one({
            "id": submission.quiz_attempt_id, "user_id": user_id
        })
        
        if not attempt_doc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Quiz attempt not found"
            )

        if attempt_doc.get("is_completed", False):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Quiz attempt has already been completed")
        
        attempt = QuizAttempt(**attempt_doc)
        
        attempt_question_ids = attempt_doc.get("questions", [])
        submitted_ids = [answer.question_id for answer in submission.answers]
        if len(submitted_ids) != len(set(submitted_ids)):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Duplicate question answers are not allowed")
        if set(submitted_ids) != set(attempt_question_ids) or len(submitted_ids) != len(attempt_question_ids):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Submit one answer or unanswered entry for every quiz question")

        question_snapshots = attempt_doc.get("question_snapshots") or []
        snapshot_mode = attempt_doc.get("snapshot_mode")
        questions_dict = {}
        if snapshot_mode == "start_snapshot" and not question_snapshots:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Quiz attempt snapshot is missing")
        if question_snapshots:
            for snapshot in question_snapshots:
                question_id = snapshot.get("id")
                if not question_id or question_id in questions_dict:
                    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Quiz attempt snapshot is invalid")
                questions_dict[question_id] = snapshot
            if set(questions_dict) != set(attempt_question_ids):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Quiz attempt snapshot is incomplete")
            snapshot_mode = snapshot_mode or "start_snapshot"
        else:
            # Legacy attempts contain IDs only. Preserve the historical fallback
            # for unchanged version-1 content, including questions since deactivated.
            cursor = self.questions_collection.find({
                "id": {"$in": attempt_question_ids},
                "subject_id": attempt_doc["subject_id"],
                "chapter_id": attempt_doc["chapter_id"],
            })
            async for q_doc in cursor:
                questions_dict[q_doc["id"]] = q_doc
            if len(questions_dict) != len(attempt_question_ids):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Legacy quiz content is unavailable")
            if any(question.get("version", 1) != 1 for question in questions_dict.values()):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This legacy attempt's questions have changed; its original grading content cannot be verified.",
                )
            snapshot_mode = "legacy_current_question_fallback"

        # Calculate server-trusted results and detailed review data.
        correct_answers = 0
        total_score = 0
        total_possible_score = 0
        unanswered_questions = 0
        total_time = 0
        validated_answers = []
        
        for answer in submission.answers:
            question = questions_dict[answer.question_id]
            options = question.get("options", [])
            correct_answer = question.get("correct_answer")
            if not isinstance(correct_answer, int) or correct_answer < 0 or correct_answer >= len(options):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Quiz question data is invalid")
            if answer.selected_answer is not None and answer.selected_answer >= len(options):
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Selected answer is not a valid option")
            if answer.time_spent > question.get("time_limit", 0):
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Question time exceeds its limit")

            is_correct = answer.selected_answer is not None and answer.selected_answer == correct_answer
            if answer.selected_answer is None:
                unanswered_questions += 1
            if is_correct:
                correct_answers += 1
                total_score += question["points"]
            total_possible_score += question["points"]
            total_time += answer.time_spent
            validated_answers.append({
                "question_id": answer.question_id,
                "question": question["question"],
                "options": options,
                "selected_answer": answer.selected_answer,
                "correct_answer": correct_answer,
                "is_correct": is_correct,
                "points_earned": question["points"] if is_correct else 0,
                "points_possible": question["points"],
                "time_spent": answer.time_spent,
                "explanation": question.get("explanation"),
                "image_url": question.get("image_url"),
            })
        
        accuracy = (correct_answers / len(attempt_question_ids)) * 100 if attempt_question_ids else 0
        cramcoins_earned = total_score
        bonus_coins = int(total_score * 0.2) if accuracy >= 80 else 0
        subject_doc = await self.subjects_collection.find_one({"id": attempt.subject_id})
        chapter_doc = await self.chapters_collection.find_one({"id": attempt.chapter_id})
        
        completed_at = datetime.utcnow()
        result = QuizResult(
            id=str(uuid.uuid4()),
            attempt_id=attempt.id,
            user_id=user_id,
            subject_name=subject_doc["name"] if subject_doc else "Unknown",
            chapter_name=chapter_doc["name"] if chapter_doc else "Unknown",
            total_questions=len(attempt_question_ids),
            correct_answers=correct_answers,
            incorrect_answers=len(attempt_question_ids) - correct_answers - unanswered_questions,
            unanswered_questions=unanswered_questions,
            total_possible_score=total_possible_score,
            total_score=total_score,
            accuracy=round(accuracy, 2),
            total_time=total_time,
            cramcoins_earned=cramcoins_earned,
            bonus_coins=bonus_coins,
            completed_at=completed_at,
            answers=validated_answers,
        )

        # This conditional write is the one-time completion/reward gate. MongoDB
        # transactions are not assumed; only the request that changes this flag
        # may proceed to update user aggregates in the route.
        update_result = await self.quiz_attempts_collection.update_one(
            {"id": submission.quiz_attempt_id, "user_id": user_id, "is_completed": False},
            {
                "$set": {
                    "completed_at": completed_at,
                    "correct_answers": correct_answers,
                    "total_score": total_score,
                    "accuracy": accuracy,
                    "total_time_spent": total_time,
                    "is_completed": True,
                    "result": result.dict(),
                    "grading_snapshot_mode": snapshot_mode,
                    "quest_event_applied": False,
                    "quest_event": {
                        "attempt_id": attempt.id,
                        "subject_id": attempt.subject_id,
                        "chapter_id": attempt.chapter_id,
                        "correct_answers": correct_answers,
                        "total_questions": len(attempt_question_ids),
                        "answered_questions": len(attempt_question_ids) - unanswered_questions,
                        "accuracy": round(accuracy, 2),
                        "event_date": completed_at.date().isoformat(),
                    },
                }
            }
        )
        if getattr(update_result, "matched_count", 0) != 1:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Quiz attempt has already been completed")
        return result

    @staticmethod
    def _utc_date(value: Optional[datetime] = None) -> str:
        current = value or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        return current.astimezone(timezone.utc).date().isoformat()

    async def _ensure_quest_templates(self) -> List[dict]:
        if self.quest_templates_collection is None:
            raise RuntimeError("Quest template collection is unavailable")
        now = datetime.now(timezone.utc)
        for template in QUEST_TEMPLATES:
            await self.quest_templates_collection.update_one(
                {"_id": template["template_id"]},
                {"$setOnInsert": {
                    **template,
                    "is_active": True,
                    "created_at": now,
                    "updated_at": now,
                }},
                upsert=True,
            )
        cursor = self.quest_templates_collection.find({"is_active": True})
        documents = await cursor.to_list(length=None)
        unique = {}
        for document in documents:
            template_id = document.get("template_id")
            if template_id:
                if template_id in unique:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Active quest templates contain duplicate template IDs",
                    )
                required = ("title", "description", "quest_type", "target_value", "reward_coins")
                if any(field not in document for field in required):
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="An active quest template is missing required configuration",
                    )
                if (
                    document.get("quest_type") not in SUPPORTED_QUEST_TYPES
                    or not isinstance(document.get("target_value"), int)
                    or document["target_value"] < 1
                    or not isinstance(document.get("reward_coins"), int)
                    or document["reward_coins"] < 0
                    or not isinstance(document.get("config", {}), dict)
                ):
                    continue
                # Keep the built-in streak quest wording aligned with its
                # actual rule: a qualifying quiz, not a calendar-day streak.
                if template_id == "qualifying_streak_1":
                    document = dict(document)
                    document["title"] = "Pass a qualifying quiz"
                    document["description"] = "Complete one quiz with at least 60% accuracy."
                unique[template_id] = document
        return list(unique.values())

    @staticmethod
    def _canonical_quest_type(quest_type: Optional[str]) -> Optional[str]:
        aliases = {
            "questions": "correct_questions",
            "streak": "qualifying_streak",
            "chapters": "perfect_chapter",
            "accuracy": "accuracy_80",
        }
        return aliases.get(quest_type, quest_type)

    async def _upgrade_legacy_daily_selection(self, daily: dict, user_id: str, date: str) -> dict:
        """Atomically append one distinct quest to an active legacy 3-quest cycle."""
        if daily.get("selection_version", 1) >= 2 and len(daily.get("quests", [])) == DAILY_QUEST_COUNT:
            return daily

        for _ in range(5):
            quests = daily.get("quests", [])
            if len(quests) == DAILY_QUEST_COUNT:
                return daily
            if len(quests) != 3:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="The active daily quest selection cannot be safely upgraded",
                )

            templates = await self._ensure_quest_templates()
            existing_template_ids = {quest.get("template_id") for quest in quests if quest.get("template_id")}
            existing_types = {
                self._canonical_quest_type(quest.get("quest_type"))
                for quest in quests
                if quest.get("quest_type")
            }
            existing_titles = {str(quest.get("title", "")).strip().casefold() for quest in quests}
            candidates = [
                template for template in templates
                if (template.get("template_id") or template.get("_id")) not in existing_template_ids
                and self._canonical_quest_type(template.get("quest_type")) not in existing_types
                and str(template.get("title", "")).strip().casefold() not in existing_titles
            ]
            if not candidates:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="No distinct active quest template is available to complete this daily selection",
                )

            template = random.choice(candidates)
            expires_at = datetime.combine(
                datetime.fromisoformat(date).date() + timedelta(days=1),
                datetime.min.time(), tzinfo=timezone.utc,
            )
            new_quest = DailyQuest(
                template_id=template.get("template_id") or template["_id"],
                title=template["title"],
                description=template["description"],
                quest_type=template["quest_type"],
                target_value=template["target_value"],
                reward_coins=template["reward_coins"],
                config=template.get("config", {}),
                date=date,
                expires_at=expires_at,
            ).model_dump()
            now = datetime.now(timezone.utc)
            upgraded = await self.daily_quests_collection.update_one(
                {
                    "_id": daily["_id"],
                    "user_id": user_id,
                    "date": date,
                    "quests": {"$size": 3},
                },
                {
                    "$push": {"quests": new_quest},
                    "$set": {"selection_version": 2, "updated_at": now},
                    "$inc": {"revision": 1},
                },
            )
            if getattr(upgraded, "matched_count", 0) == 1:
                return await self.daily_quests_collection.find_one({"_id": daily["_id"]})

            # Another request may have completed the upgrade or a quiz event
            # may have changed this same document. Re-read before deciding.
            daily = await self.daily_quests_collection.find_one({"_id": daily["_id"]})
            if not daily:
                raise RuntimeError("Daily quest selection disappeared during compatibility upgrade")
        if len(daily.get("quests", [])) == DAILY_QUEST_COUNT:
            return daily
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The active daily quest selection changed too often to upgrade safely",
        )

    async def _find_unique_daily_selection(self, user_id: str, date: str) -> Optional[dict]:
        existing_cursor = self.daily_quests_collection.find({"user_id": user_id, "date": date})
        existing_records = await existing_cursor.to_list(length=2)
        if len(existing_records) > 1:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Multiple daily quest records exist for this user and UTC date",
            )
        return existing_records[0] if existing_records else None

    async def _get_or_create_daily_selection(self, user_id: str, date: str) -> dict:
        existing = await self._find_unique_daily_selection(user_id, date)
        if existing:
            if len(existing.get("quests", [])) == 3:
                return await self._upgrade_legacy_daily_selection(existing, user_id, date)
            if len(existing.get("quests", [])) != DAILY_QUEST_COUNT:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="The active daily quest selection has an unsupported quest count",
                )
            return existing

        templates = await self._ensure_quest_templates()
        if len(templates) < DAILY_QUEST_COUNT:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="At least four active daily quest templates are required",
            )
        selected = random.sample(templates, DAILY_QUEST_COUNT)
        now = datetime.now(timezone.utc)
        expires_at = datetime.combine(
            datetime.fromisoformat(date).date() + timedelta(days=1),
            datetime.min.time(), tzinfo=timezone.utc,
        )
        quests = []
        for template in selected:
            quests.append(DailyQuest(
                template_id=template.get("template_id") or template["_id"],
                title=template["title"],
                description=template["description"],
                quest_type=template["quest_type"],
                target_value=template["target_value"],
                reward_coins=template["reward_coins"],
                config=template.get("config", {}),
                date=date,
                expires_at=expires_at,
            ).model_dump())

        # MongoDB's built-in _id uniqueness is the creation lock. Legacy
        # random-ID daily documents are read above and are never overwritten.
        daily_id = f"daily-v2:{user_id}:{date}"
        document = {
            "_id": daily_id,
            "user_id": user_id,
            "date": date,
            "selection_version": 2,
            "quests": quests,
            "completed_count": 0,
            "total_coins_earned": 0,
            "processed_attempt_ids": [],
            "revision": 0,
            "milestone_claimed_at": None,
            "created_at": now,
            "updated_at": now,
        }
        try:
            await self.daily_quests_collection.insert_one(document)
            return document
        except DuplicateKeyError:
            created = await self.daily_quests_collection.find_one({"_id": daily_id})
            if created:
                same_cycle = await self.daily_quests_collection.find({"user_id": user_id, "date": date}).to_list(length=2)
                if len(same_cycle) > 1:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Concurrent legacy initialization created duplicate daily quest records",
                    )
                return created
            # A legacy user/date record may have raced the read. Preserve it.
            legacy = await self.daily_quests_collection.find_one({"user_id": user_id, "date": date})
            if legacy:
                return legacy
            raise

    async def _daily_response(self, daily: dict) -> dict:
        user = await self.users_collection.find_one({"id": daily["user_id"]}) or {}
        applied_keys = set(user.get("reward_claim_keys", []))
        ledger_cursor = self.quest_reward_ledger_collection.find({
            "user_id": daily["user_id"], "date": daily["date"]
        }) if self.quest_reward_ledger_collection is not None else None
        ledger_docs = await ledger_cursor.to_list(length=None) if ledger_cursor else []
        ledger_by_key = {item.get("_id"): item for item in ledger_docs}
        quests = []
        completed_count = 0
        for stored in daily.get("quests", []):
            quest = copy.deepcopy(stored)
            if self._canonical_quest_type(quest.get("quest_type")) == "qualifying_streak":
                quest["title"] = "Pass a qualifying quiz"
                quest["description"] = "Complete one quiz with at least 60% accuracy."
            completed = bool(quest.get("is_completed") or quest.get("current_progress", 0) >= quest.get("target_value", 1))
            key = f"quest:{daily['user_id']}:{daily['date']}:{quest.get('id')}"
            claimed = bool(quest.get("is_claimed") or key in applied_keys)
            quest["is_completed"] = completed
            quest["is_claimed"] = claimed
            quest["status"] = "claimed" if claimed else ("completed" if completed else "in_progress")
            if claimed and not quest.get("claimed_at"):
                quest["claimed_at"] = (ledger_by_key.get(key) or {}).get("claim_recorded_at") or (ledger_by_key.get(key) or {}).get("created_at")
            quest["can_claim"] = daily["date"] == self._utc_date() and completed and not claimed
            quests.append(quest)
            completed_count += int(completed)

        milestone_key = f"daily-bonus:{daily['user_id']}:{daily['date']}"
        milestone_claimed = bool(
            daily.get("milestone_claimed_at") or milestone_key in applied_keys
        )
        total = DAILY_QUEST_COUNT
        progress = min(completed_count, total) * 25
        is_v2_four_quest_cycle = daily.get("selection_version", 1) >= 2 and len(quests) == DAILY_QUEST_COUNT
        milestone = {
            "completed_count": min(completed_count, total),
            "total_quests": total,
            "progress_percent": progress,
            "reward_coins": DAILY_MILESTONE_REWARD,
            "is_claimed": milestone_claimed,
            "claimed_at": daily.get("milestone_claimed_at") or (
                (ledger_by_key.get(milestone_key) or {}).get("claim_recorded_at")
                or (ledger_by_key.get(milestone_key) or {}).get("created_at")
            ),
            "can_claim": (
                is_v2_four_quest_cycle and daily["date"] == self._utc_date()
                and completed_count == DAILY_QUEST_COUNT and not milestone_claimed
            ),
        }
        return {
            "user_id": daily["user_id"],
            "date": daily["date"],
            "quests": quests,
            "completed_count": completed_count,
            "total_coins_earned": daily.get("total_coins_earned", 0),
            "selection_version": daily.get("selection_version", 1),
            "milestone": milestone,
        }

    async def get_daily_quests(self, user_id: str) -> dict:
        """Return the stable user selection for the current UTC day."""
        date = self._utc_date()
        daily = await self._get_or_create_daily_selection(user_id, date)
        await self.process_pending_quest_events(user_id)
        daily = await self.daily_quests_collection.find_one({"_id": daily["_id"]}) or daily
        return await self._daily_response(daily)

    @staticmethod
    def _event_delta(quest: dict, event: dict) -> int:
        quest_type = quest.get("quest_type")
        accuracy = event.get("accuracy", 0)
        minimum_accuracy = quest.get("config", {}).get("minimum_accuracy")
        if quest_type in ("correct_questions", "questions"):
            return event.get("correct_answers", 0)
        if quest_type in ("qualifying_streak", "streak"):
            return 1 if accuracy >= (minimum_accuracy if minimum_accuracy is not None else 60) else 0
        if quest_type in ("perfect_chapter", "chapters"):
            return 1 if accuracy == 100 else 0
        if quest_type in ("accuracy_80",):
            return 1 if accuracy >= (minimum_accuracy if minimum_accuracy is not None else 80) else 0
        if quest_type == "accuracy":
            # Preserve legacy progress semantics without treating it as a new template.
            return 1 if accuracy >= (minimum_accuracy if minimum_accuracy is not None else 80) else 0
        if quest_type == "quiz_count":
            return 1
        if quest_type == "question_count":
            return event.get("answered_questions", event.get("total_questions", 0))
        if quest_type == "perfect_quiz":
            return 1 if accuracy >= (minimum_accuracy if minimum_accuracy is not None else 100) else 0
        if quest_type == "different_subjects":
            return 0
        return 0

    async def _apply_daily_quest_event(self, user_id: str, event: dict) -> None:
        date = event.get("event_date")
        if not date:
            raise ValueError("Quiz quest event is missing its UTC event date")
        # Only the selection active on the quiz completion date receives the event.
        if date != self._utc_date():
            return
        daily = await self._get_or_create_daily_selection(user_id, date)
        attempt_id = event["attempt_id"]

        for _ in range(25):
            if attempt_id in daily.get("processed_attempt_ids", []):
                return
            updated_quests = copy.deepcopy(daily.get("quests", []))
            for quest in updated_quests:
                if quest.get("is_claimed") or quest.get("is_completed"):
                    continue
                if quest.get("quest_type") == "different_subjects":
                    subjects = quest.setdefault("progress_subject_ids", [])
                    subject_id = event.get("subject_id")
                    if subject_id and subject_id not in subjects:
                        subjects.append(subject_id)
                        quest["current_progress"] = min(len(subjects), quest["target_value"])
                else:
                    increment = self._event_delta(quest, event)
                    quest["current_progress"] = max(
                        0,
                        min(quest.get("target_value", 0), quest.get("current_progress", 0) + increment),
                    )
                if quest.get("current_progress", 0) >= quest.get("target_value", 1):
                    quest["is_completed"] = True

            completed_count = sum(
                1 for quest in updated_quests
                if quest.get("is_completed") or quest.get("current_progress", 0) >= quest.get("target_value", 1)
            )
            revision = daily.get("revision", 0)
            revision_filter = {"revision": revision} if "revision" in daily else {"revision": {"$exists": False}}
            result = await self.daily_quests_collection.update_one(
                {"_id": daily["_id"], "processed_attempt_ids": {"$ne": attempt_id}, **revision_filter},
                {
                    "$set": {
                        "quests": updated_quests,
                        "completed_count": completed_count,
                        "updated_at": datetime.now(timezone.utc),
                    },
                    "$addToSet": {"processed_attempt_ids": attempt_id},
                    "$inc": {"revision": 1},
                },
            )
            if getattr(result, "matched_count", 0) == 1:
                return
            daily = await self.daily_quests_collection.find_one({"_id": daily["_id"]})
            if not daily:
                raise RuntimeError("Daily quest selection disappeared while applying quiz progress")
        raise RuntimeError("Daily quest progress changed too often; retry the read safely")

    async def _process_attempt_quest_event(self, attempt: dict) -> None:
        if attempt.get("quest_event_applied") or not attempt.get("quest_event"):
            return
        event = attempt["quest_event"]
        await self._apply_daily_quest_event(attempt["user_id"], event)
        marked = await self.quiz_attempts_collection.update_one(
            {"id": attempt["id"], "user_id": attempt["user_id"], "quest_event_applied": False},
            {"$set": {"quest_event_applied": True}},
        )
        if getattr(marked, "matched_count", 0) != 1:
            latest = await self.quiz_attempts_collection.find_one({"id": attempt["id"], "user_id": attempt["user_id"]})
            if not (latest or {}).get("quest_event_applied"):
                raise RuntimeError("Quest event progress was applied but its attempt marker was not persisted")

    async def process_pending_quest_events(self, user_id: str) -> None:
        cursor = self.quiz_attempts_collection.find({
            "user_id": user_id,
            "is_completed": True,
            "quest_event": {"$exists": True},
            "quest_event_applied": {"$ne": True},
        })
        pending = await cursor.to_list(length=None)
        for attempt in pending:
            await self._process_attempt_quest_event(attempt)

    async def _apply_reward_once(self, user_id: str, key: str, amount: int, kind: str, date: str, quest_id: Optional[str] = None) -> dict:
        if self.quest_reward_ledger_collection is None:
            raise RuntimeError("Quest reward ledger collection is unavailable")
        async def transaction_body(session):
            user = await self.users_collection.find_one(
                {"id": user_id, "is_active": True}, session=session
            )
            if not user:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active user not found")
            prior_ledger = await self.quest_reward_ledger_collection.find_one({"_id": key}, session=session)
            if key in user.get("reward_claim_keys", []):
                if prior_ledger and prior_ledger.get("amount") != amount:
                    raise RuntimeError("Quest reward ledger contains a conflicting claim")
                return {"cramcoins": int(user.get("cramcoins", 0))}
            if prior_ledger:
                raise RuntimeError("Quest reward ledger exists without its committed balance claim")

            now = datetime.now(timezone.utc)
            await self.quest_reward_ledger_collection.insert_one({
                "_id": key, "user_id": user_id, "date": date, "kind": kind,
                "quest_id": quest_id, "amount": amount, "created_at": now,
            }, session=session)
            progression = progression_award_state(user, amount)
            history = await BalanceHistoryService(self.db).apply_balance_change(
                session=session,
                user_id=user_id,
                event_id=f"quest:{key}",
                event_type=kind,
                source_id=quest_id or key,
                delta=amount,
                extra_update={
                    "$addToSet": {"reward_claim_keys": key},
                    "$inc": {"level_progression_points": amount},
                    "$set": {
                        "level": progression["level"],
                        "level_baseline": progression["level_baseline"],
                        "level_baseline_points": progression["level_baseline_points"],
                        "updated_at": now,
                    },
                },
            )
            updated_user = history["user"]
            await self.quest_reward_ledger_collection.update_one(
                {"_id": key},
                {"$set": {
                    "previous_balance": updated_user["cramcoins"] - amount,
                    "resulting_balance": updated_user["cramcoins"],
                    "applied": True,
                    "applied_at": updated_user["balance_history_at"],
                }},
                session=session,
            )
            return {"cramcoins": int(updated_user["cramcoins"])}

        return await run_required_transaction(self.db, transaction_body)

    async def claim_daily_quest(self, user_id: str, quest_id: str) -> dict:
        today = self._utc_date()
        daily = await self._find_unique_daily_selection(user_id, today)
        if not daily:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Today's quest was not found")
        quest = next((item for item in daily.get("quests", []) if item.get("id") == quest_id), None)
        if not quest:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Quest not found")
        key = f"quest:{user_id}:{today}:{quest_id}"
        if quest.get("is_claimed"):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Quest reward has already been claimed")
        completed = bool(quest.get("is_completed") or quest.get("current_progress", 0) >= quest.get("target_value", 1))
        if not completed:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Quest is not complete")
        reward = quest.get("reward_coins")
        if not isinstance(reward, int) or reward < 0:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Quest reward configuration is invalid")
        balance = await self._apply_reward_once(user_id, key, reward, "quest", today, quest_id)
        claimed_at = datetime.now(timezone.utc)
        update_result = await self.daily_quests_collection.update_one(
            {"_id": daily["_id"], "quests": {"$elemMatch": {"id": quest_id, "is_claimed": {"$ne": True}}}},
            {
                "$set": {"quests.$.is_claimed": True, "quests.$.claimed_at": claimed_at},
                "$inc": {"total_coins_earned": reward, "revision": 1},
            },
        )
        # A zero match is valid only when a concurrent/retried claim already
        # recorded the state; otherwise surface the inconsistency for recovery.
        if getattr(update_result, "matched_count", 0) != 1:
            latest = await self.daily_quests_collection.find_one({"_id": daily["_id"]})
            latest_quest = next((item for item in (latest or {}).get("quests", []) if item.get("id") == quest_id), {})
            if not latest_quest.get("is_claimed"):
                raise RuntimeError("Reward was applied but the quest claim state could not be persisted")
        ledger_update = await self.quest_reward_ledger_collection.update_one(
            {"_id": key}, {"$set": {"claim_recorded": True, "claim_recorded_at": claimed_at}}
        )
        if getattr(ledger_update, "matched_count", 0) != 1:
            raise RuntimeError("Quest claim was saved but its ledger record could not be updated")
        updated_daily = await self.daily_quests_collection.find_one({"_id": daily["_id"]})
        response = await self._daily_response(updated_daily)
        updated_quest = next(item for item in response["quests"] if item["id"] == quest_id)
        return {"balance": balance["cramcoins"], "quest": updated_quest, "daily_quests": response}

    async def claim_daily_bonus(self, user_id: str) -> dict:
        today = self._utc_date()
        daily = await self._find_unique_daily_selection(user_id, today)
        if not daily or daily.get("selection_version", 1) < 2 or len(daily.get("quests", [])) != DAILY_QUEST_COUNT:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Daily milestone is unavailable for this quest cycle")
        if not all(item.get("is_completed") or item.get("current_progress", 0) >= item.get("target_value", 1) for item in daily["quests"]):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Complete all four daily quests first")
        key = f"daily-bonus:{user_id}:{today}"
        user = await self.users_collection.find_one({"id": user_id}) or {}
        if daily.get("milestone_claimed_at") and key in user.get("reward_claim_keys", []):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Daily milestone has already been claimed")
        balance = await self._apply_reward_once(user_id, key, DAILY_MILESTONE_REWARD, "daily_milestone", today)
        claimed_at = datetime.now(timezone.utc)
        milestone_update = await self.daily_quests_collection.update_one(
            {"_id": daily["_id"], "milestone_claimed_at": None},
            {
                "$set": {"milestone_claimed_at": claimed_at},
                "$inc": {"total_coins_earned": DAILY_MILESTONE_REWARD, "revision": 1},
            },
        )
        if getattr(milestone_update, "matched_count", 0) != 1:
            latest = await self.daily_quests_collection.find_one({"_id": daily["_id"]})
            if not (latest or {}).get("milestone_claimed_at"):
                raise RuntimeError("Milestone reward was applied but its claim state could not be persisted")
        ledger_update = await self.quest_reward_ledger_collection.update_one(
            {"_id": key}, {"$set": {"claim_recorded": True, "claim_recorded_at": claimed_at}}
        )
        if getattr(ledger_update, "matched_count", 0) != 1:
            raise RuntimeError("Milestone claim was saved but its ledger record could not be updated")
        updated = await self.daily_quests_collection.find_one({"_id": daily["_id"]})
        return {"balance": balance["cramcoins"], "daily_quests": await self._daily_response(updated)}

async def get_quiz_service() -> QuizService:
    db = await get_database()
    return QuizService(db)
