"""Isolated tests for rotating daily quests and idempotent rewards."""
import asyncio
import copy
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from services.quiz_service import DAILY_QUEST_COUNT, QUEST_TEMPLATES, QuizService
from services.user_service import UserService
from models.user import UserProfile
from routes import quiz as quiz_routes
from utils.auth import get_current_user_id
from services.balance_history_service import META_ID, subject_key


def matches(document, query):
    for key, expected in query.items():
        actual = document.get(key)
        if isinstance(expected, dict):
            if "$ne" in expected and actual == expected["$ne"]:
                return False
            if "$size" in expected and len(actual or []) != expected["$size"]:
                return False
            if "$exists" in expected and (key in document) != expected["$exists"]:
                return False
            if "$elemMatch" in expected and not any(matches(item, expected["$elemMatch"]) for item in (actual or [])):
                return False
        elif actual != expected:
            return False
    return True


class FakeCursor:
    def __init__(self, documents):
        self.documents = documents

    async def to_list(self, length=None):
        await asyncio.sleep(0)
        return self.documents[:length] if length is not None else self.documents

    def sort(self, field, direction=None):
        names = field if isinstance(field, list) else [(field, direction)]
        for name, order in reversed(names):
            self.documents.sort(key=lambda row: row.get(name), reverse=order < 0)
        return self


class FakeCollection:
    def __init__(self, documents=()):
        self.documents = [copy.deepcopy(item) for item in documents]

    async def find_one(self, query, **_kwargs):
        await asyncio.sleep(0)
        found = next((item for item in self.documents if matches(item, query)), None)
        return copy.deepcopy(found) if found else None

    def find(self, query, *_args, **_kwargs):
        return FakeCursor([copy.deepcopy(item) for item in self.documents if matches(item, query)])

    async def insert_one(self, document, **_kwargs):
        await asyncio.sleep(0)
        if any(item.get("_id") == document.get("_id") for item in self.documents):
            raise DuplicateKeyError("duplicate _id")
        self.documents.append(copy.deepcopy(document))

    async def update_one(self, query, update, upsert=False, **_kwargs):
        await asyncio.sleep(0)
        document = next((item for item in self.documents if matches(item, query)), None)
        if document is None:
            if not upsert:
                return type("Result", (), {"matched_count": 0})()
            document = {key: value for key, value in query.items() if not isinstance(value, dict)}
            document.update(copy.deepcopy(update.get("$setOnInsert", {})))
            self.documents.append(document)
            return type("Result", (), {"matched_count": 0})()

        for key, value in update.get("$set", {}).items():
            if key.startswith("quests.$."):
                quest_id = query["quests"]["$elemMatch"]["id"]
                field = key.split("$.", 1)[1]
                for quest in document["quests"]:
                    if quest.get("id") == quest_id:
                        quest[field] = copy.deepcopy(value)
                        break
            else:
                document[key] = copy.deepcopy(value)
        for key, value in update.get("$inc", {}).items():
            document[key] = document.get(key, 0) + value
        for key, value in update.get("$addToSet", {}).items():
            document.setdefault(key, [])
            if value not in document[key]:
                document[key].append(copy.deepcopy(value))
        for key, value in update.get("$push", {}).items():
            document.setdefault(key, []).append(copy.deepcopy(value))
        for key in update.get("$currentDate", {}):
            document[key] = datetime.now(timezone.utc)
        return type("Result", (), {"matched_count": 1})()

    async def find_one_and_update(self, query, update, **_kwargs):
        document = next((item for item in self.documents if matches(item, query)), None)
        if document is None:
            return None
        for key, value in update.get("$set", {}).items(): document[key] = copy.deepcopy(value)
        for key, value in update.get("$inc", {}).items(): document[key] = document.get(key, 0) + value
        for key, value in update.get("$addToSet", {}).items():
            document.setdefault(key, [])
            if value not in document[key]: document[key].append(copy.deepcopy(value))
        for key in update.get("$currentDate", {}): document[key] = datetime.now(timezone.utc)
        return copy.deepcopy(document)


class FakeDatabase:
    def __init__(self, daily=None):
        key = subject_key("user-1")
        self.users = FakeCollection([{
            "_id": "mongo-user-1", "id": "user-1", "cramcoins": 0, "level": "Novice",
            "reward_claim_keys": [], "is_active": True, "balance_history_revision": 0,
            "balance_history_subject_key": key,
        }])
        self.user_stats = FakeCollection()
        self.subjects = FakeCollection()
        self.chapters = FakeCollection()
        self.questions = FakeCollection()
        self.quiz_attempts = FakeCollection()
        self.daily_quests = FakeCollection(daily or [])
        self.quest_templates = FakeCollection()
        self.quest_reward_ledger = FakeCollection()
        self.collections = {
            "users": self.users, "user_stats": self.user_stats, "subjects": self.subjects,
            "chapters": self.chapters, "questions": self.questions,
            "quiz_attempts": self.quiz_attempts, "daily_quests": self.daily_quests,
            "quest_templates": self.quest_templates, "quest_reward_ledger": self.quest_reward_ledger,
            "balance_history_meta": FakeCollection([{"_id": META_ID, "status": "active",
                "coverage_start": datetime(2020, 1, 1, tzinfo=timezone.utc)}]),
            "cramcoin_balance_baselines": FakeCollection([{"_id": key, "user_id": "user-1",
                "subject_key": key, "balance": 0, "revision": 0,
                "captured_at": datetime(2020, 1, 1, tzinfo=timezone.utc), "is_active": True,
                "mongo_id": "mongo-user-1"}]),
            "cramcoin_balance_events": FakeCollection(),
        }
        self.transaction_lock = asyncio.Lock()
        self.client = FakeClient(self)

    def __getitem__(self, name):
        if name not in self.collections:
            self.collections[name] = FakeCollection()
        return self.collections[name]


class FakeSession:
    def __init__(self, db): self.db = db
    async def __aenter__(self): return self
    async def __aexit__(self, *_args): return False
    async def with_transaction(self, callback):
        async with self.db.transaction_lock:
            before = {name: copy.deepcopy(collection.documents) for name, collection in self.db.collections.items()}
            try:
                return await callback(self)
            except Exception:
                for name, documents in before.items(): self.db.collections[name].documents = documents
                raise


class FakeClient:
    def __init__(self, db): self.db = db
    async def start_session(self): return FakeSession(self.db)


def run(coro):
    return asyncio.run(coro)


class DailyQuestTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDatabase()
        self.service = QuizService(self.db)
        self.day = "2026-12-12"
        self.date_patch = patch.object(QuizService, "_utc_date", return_value=self.day)
        self.date_patch.start()
        self.addCleanup(self.date_patch.stop)

    def select_types(self, *quest_types):
        by_type = {item["quest_type"]: item for item in QUEST_TEMPLATES}
        selected = [by_type[item] for item in quest_types]
        selected_ids = {item["template_id"] for item in selected}
        selected.extend(item for item in QUEST_TEMPLATES if item["template_id"] not in selected_ids)
        return patch("services.quiz_service.random.sample", return_value=selected[:DAILY_QUEST_COUNT])

    def event(self, attempt, correct=0, total=10, accuracy=None, subject="subject-a"):
        return {
            "attempt_id": attempt,
            "subject_id": subject,
            "chapter_id": "chapter-a",
            "correct_answers": correct,
            "total_questions": total,
            "answered_questions": total,
            "accuracy": accuracy if accuracy is not None else correct / total * 100,
            "event_date": self.day,
        }

    def test_four_distinct_templates_are_selected_and_repeat_is_stable(self):
        with patch("services.quiz_service.random.sample", side_effect=lambda pool, count: pool[:count]):
            first = run(self.service.get_daily_quests("user-1"))
            second = run(self.service.get_daily_quests("user-1"))
        self.assertEqual(len(first["quests"]), DAILY_QUEST_COUNT)
        self.assertEqual(len({q["template_id"] for q in first["quests"]}), DAILY_QUEST_COUNT)
        self.assertEqual([q["id"] for q in first["quests"]], [q["id"] for q in second["quests"]])
        self.assertEqual(len(self.db.daily_quests.documents), 1)

    def test_concurrent_first_requests_create_one_daily_document(self):
        async def requests():
            return await asyncio.gather(
                self.service.get_daily_quests("user-1"),
                self.service.get_daily_quests("user-1"),
            )
        with patch("services.quiz_service.random.sample", side_effect=lambda pool, count: pool[:count]):
            first, second = run(requests())
        self.assertEqual(len(self.db.daily_quests.documents), 1)
        self.assertEqual([q["id"] for q in first["quests"]], [q["id"] for q in second["quests"]])

    def test_users_receive_independent_selections(self):
        selections = [list(QUEST_TEMPLATES[:4]), list(QUEST_TEMPLATES[4:8])]
        with patch("services.quiz_service.random.sample", side_effect=selections):
            first = run(self.service.get_daily_quests("user-1"))
            second = run(self.service.get_daily_quests("user-2"))
        self.assertNotEqual(
            {q["template_id"] for q in first["quests"]},
            {q["template_id"] for q in second["quests"]},
        )

    def test_utc_date_rollover_creates_new_cycle(self):
        with patch("services.quiz_service.random.sample", side_effect=lambda pool, count: pool[:count]):
            run(self.service.get_daily_quests("user-1"))
            with patch.object(QuizService, "_utc_date", return_value="2026-12-13"):
                next_day = run(self.service.get_daily_quests("user-1"))
        self.assertEqual(next_day["date"], "2026-12-13")
        self.assertEqual(len(self.db.daily_quests.documents), 2)

    def test_fewer_than_four_active_templates_returns_controlled_error(self):
        self.db.quest_templates = FakeCollection([
            {"_id": item["template_id"], "template_id": item["template_id"], "title": item["title"], "description": item["description"], "quest_type": item["quest_type"], "target_value": item["target_value"], "reward_coins": item["reward_coins"], "is_active": False}
            for item in QUEST_TEMPLATES
        ] + [
            {"_id": f"extra-{i}", "template_id": f"extra-{i}", "title": "x", "description": "x", "quest_type": "quiz_count", "target_value": 1, "reward_coins": 1, "is_active": True}
            for i in range(3)
        ])
        self.service.quest_templates_collection = self.db.quest_templates
        with self.assertRaises(HTTPException) as caught:
            run(self.service.get_daily_quests("user-1"))
        self.assertEqual(caught.exception.status_code, 503)

    def test_correct_question_progress_is_incremental_capped_and_idempotent(self):
        with self.select_types("correct_questions"):
            run(self.service.get_daily_quests("user-1"))
        run(self.service._apply_daily_quest_event("user-1", self.event("attempt-1", 2)))
        run(self.service._apply_daily_quest_event("user-1", self.event("attempt-1", 2)))
        run(self.service._apply_daily_quest_event("user-1", self.event("attempt-2", 8)))
        quest = self.db.daily_quests.documents[0]["quests"][0]
        self.assertEqual(quest["current_progress"], 5)
        self.assertTrue(quest["is_completed"])
        self.assertEqual(len(self.db.daily_quests.documents[0]["processed_attempt_ids"]), 2)
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 0)

    def test_streak_uses_existing_sixty_percent_qualifying_rule(self):
        with self.select_types("qualifying_streak"):
            run(self.service.get_daily_quests("user-1"))
        run(self.service._apply_daily_quest_event("user-1", self.event("low", accuracy=59)))
        self.assertEqual(self.db.daily_quests.documents[0]["quests"][0]["current_progress"], 0)
        run(self.service._apply_daily_quest_event("user-1", self.event("qualifies", accuracy=60)))
        self.assertEqual(self.db.daily_quests.documents[0]["quests"][0]["current_progress"], 1)

    def test_perfect_chapter_ignores_lower_template_threshold_and_requires_exactly_one_hundred(self):
        templates = [copy.deepcopy(template) for template in QUEST_TEMPLATES]
        perfect_template = next(item for item in templates if item["quest_type"] == "perfect_chapter")
        perfect_template["config"]["minimum_accuracy"] = 50
        with patch("services.quiz_service.QUEST_TEMPLATES", tuple(templates)), patch(
            "services.quiz_service.random.sample", side_effect=lambda pool, count: pool[:count]
        ):
            run(self.service.get_daily_quests("user-1"))
        quest = next(
            item for item in self.db.daily_quests.documents[0]["quests"]
            if item["quest_type"] == "perfect_chapter"
        )
        self.assertEqual(quest["config"]["minimum_accuracy"], 50)
        for accuracy in (80, 90, 99):
            run(self.service._apply_daily_quest_event(
                "user-1", self.event(f"below-{accuracy}", accuracy=accuracy)
            ))
            stored_quest = next(item for item in self.db.daily_quests.documents[0]["quests"] if item["id"] == quest["id"])
            self.assertEqual(stored_quest["current_progress"], 0)
            self.assertFalse(stored_quest["is_completed"])
        run(self.service._apply_daily_quest_event("user-1", self.event("perfect", accuracy=100)))
        stored_quest = next(item for item in self.db.daily_quests.documents[0]["quests"] if item["id"] == quest["id"])
        self.assertTrue(stored_quest["is_completed"])
        run(self.service._apply_daily_quest_event("user-1", self.event("perfect", accuracy=100)))
        stored_quest = next(item for item in self.db.daily_quests.documents[0]["quests"] if item["id"] == quest["id"])
        self.assertEqual(stored_quest["current_progress"], 1)

    def test_streak_template_wording_describes_qualifying_quiz_not_calendar_days(self):
        template = next(item for item in QUEST_TEMPLATES if item["quest_type"] == "qualifying_streak")
        self.assertEqual(template["title"], "Pass a qualifying quiz")
        self.assertIn("one quiz", template["description"])
        self.assertNotIn("day", template["title"].lower())
        self.assertNotIn("daily", template["description"].lower())
        legacy = {
            "user_id": "user-1", "date": self.day,
            "quests": [{"id": "old-streak", "quest_type": "streak", "title": "Maintain your streak", "description": "Maintain your daily streak", "target_value": 1, "current_progress": 0}],
        }
        response = run(self.service._daily_response(legacy))
        self.assertEqual(response["quests"][0]["title"], "Pass a qualifying quiz")
        self.assertEqual(response["quests"][0]["description"], "Complete one quiz with at least 60% accuracy.")
        self.assertEqual(legacy["quests"][0]["title"], "Maintain your streak")

    def test_accuracy_threshold_and_quiz_count_derive_from_submitted_events(self):
        with self.select_types("accuracy_80", "quiz_count"):
            run(self.service.get_daily_quests("user-1"))
        run(self.service._apply_daily_quest_event("user-1", self.event("a", accuracy=79)))
        run(self.service._apply_daily_quest_event("user-1", self.event("b", accuracy=80)))
        quests = self.db.daily_quests.documents[0]["quests"]
        self.assertEqual([q["current_progress"] for q in quests[:2]], [1, 2])

    def test_question_count_perfect_quiz_and_distinct_subjects(self):
        with self.select_types("question_count", "perfect_quiz", "different_subjects"):
            run(self.service.get_daily_quests("user-1"))
        run(self.service._apply_daily_quest_event("user-1", self.event("a", total=10, accuracy=100)))
        run(self.service._apply_daily_quest_event("user-1", self.event("b", total=15, accuracy=100, subject="subject-b")))
        quests = self.db.daily_quests.documents[0]["quests"]
        self.assertEqual(quests[0]["current_progress"], 20)
        self.assertTrue(quests[1]["is_completed"])
        self.assertEqual(quests[2]["current_progress"], 2)

    def test_milestone_progress_uses_twenty_five_percent_per_completed_quest(self):
        with patch("services.quiz_service.random.sample", side_effect=lambda pool, count: pool[:count]):
            response = run(self.service.get_daily_quests("user-1"))
        daily = self.db.daily_quests.documents[0]
        values = []
        for completed in range(5):
            for index, quest in enumerate(daily["quests"]):
                quest["is_completed"] = index < completed
                quest["current_progress"] = quest["target_value"] if index < completed else 0
            values.append(run(self.service.get_daily_quests("user-1"))["milestone"]["progress_percent"])
        self.assertEqual(values, [0, 25, 50, 75, 100])

    def make_completed_cycle(self):
        with patch("services.quiz_service.random.sample", side_effect=lambda pool, count: pool[:count]):
            run(self.service.get_daily_quests("user-1"))
        daily = self.db.daily_quests.documents[0]
        for quest in daily["quests"]:
            quest["is_completed"] = True
            quest["current_progress"] = quest["target_value"]
        return daily

    def test_individual_claim_credits_stored_reward_and_marks_state(self):
        daily = self.make_completed_cycle()
        quest = daily["quests"][0]
        result = run(self.service.claim_daily_quest("user-1", quest["id"]))
        self.assertEqual(result["balance"], quest["reward_coins"])
        self.assertEqual(result["quest"]["status"], "claimed")
        self.assertEqual(self.db.users.documents[0]["cramcoins"], quest["reward_coins"])
        self.assertTrue(self.db.quest_reward_ledger.documents[0]["applied"])
        self.assertEqual(len(self.db["cramcoin_balance_events"].documents), 1)
        self.assertEqual(self.db["cramcoin_balance_events"].documents[0]["delta"], quest["reward_coins"])

    def test_duplicate_individual_claim_returns_conflict_without_double_credit(self):
        daily = self.make_completed_cycle()
        quest_id = daily["quests"][0]["id"]
        run(self.service.claim_daily_quest("user-1", quest_id))
        with self.assertRaises(HTTPException) as caught:
            run(self.service.claim_daily_quest("user-1", quest_id))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(len(self.db.users.documents[0]["reward_claim_keys"]), 1)

    def test_concurrent_individual_claims_apply_reward_once(self):
        daily = self.make_completed_cycle()
        quest = daily["quests"][0]
        async def claims():
            return await asyncio.gather(
                self.service.claim_daily_quest("user-1", quest["id"]),
                self.service.claim_daily_quest("user-1", quest["id"]),
            )
        run(claims())
        self.assertEqual(self.db.users.documents[0]["cramcoins"], quest["reward_coins"])
        self.assertEqual(len(self.db.users.documents[0]["reward_claim_keys"]), 1)

    def test_milestone_can_be_claimed_before_individual_rewards(self):
        daily = self.make_completed_cycle()
        result = run(self.service.claim_daily_bonus("user-1"))
        self.assertEqual(result["balance"], 100)
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 100)
        self.assertTrue(all(not quest.get("is_claimed", False) for quest in daily["quests"]))
        self.assertEqual(result["daily_quests"]["milestone"]["progress_percent"], 100)

    def test_duplicate_and_concurrent_milestone_claims_award_once(self):
        self.make_completed_cycle()
        async def claims():
            return await asyncio.gather(
                self.service.claim_daily_bonus("user-1"),
                self.service.claim_daily_bonus("user-1"),
            )
        run(claims())
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 100)
        self.assertEqual(len(self.db.users.documents[0]["reward_claim_keys"]), 1)
        with self.assertRaises(HTTPException) as caught:
            run(self.service.claim_daily_bonus("user-1"))
        self.assertEqual(caught.exception.status_code, 409)

    def test_daily_reset_does_not_carry_claim_state_into_new_cycle(self):
        daily = self.make_completed_cycle()
        quest = daily["quests"][0]
        run(self.service.claim_daily_quest("user-1", quest["id"]))
        with patch.object(QuizService, "_utc_date", return_value="2026-12-13"):
            new_day = run(self.service.get_daily_quests("user-1"))
        self.assertEqual(new_day["date"], "2026-12-13")
        self.assertTrue(all(item["status"] == "in_progress" for item in new_day["quests"]))
        self.assertEqual(self.db.users.documents[0]["cramcoins"], quest["reward_coins"])

    def test_milestone_is_ineligible_until_all_four_quests_complete(self):
        self.make_completed_cycle()
        self.db.daily_quests.documents[0]["quests"][0]["is_completed"] = False
        self.db.daily_quests.documents[0]["quests"][0]["current_progress"] = 0
        with self.assertRaises(HTTPException) as caught:
            run(self.service.claim_daily_bonus("user-1"))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 0)

    def test_individual_and_milestone_rewards_have_separate_idempotency_keys(self):
        daily = self.make_completed_cycle()
        quest = daily["quests"][0]
        run(self.service.claim_daily_quest("user-1", quest["id"]))
        run(self.service.claim_daily_bonus("user-1"))
        self.assertEqual(self.db.users.documents[0]["cramcoins"], quest["reward_coins"] + 100)
        self.assertEqual(len(self.db.quest_reward_ledger.documents), 2)
        self.assertEqual(len(self.db["cramcoin_balance_events"].documents), 2)

    def test_quiz_coin_increment_and_quest_claim_do_not_overwrite_each_other(self):
        daily = self.make_completed_cycle()
        quest = daily["quests"][0]
        profile = UserProfile(
            id="user-1", email="student@example.com", in_game_name="Student",
            password_hash="test-hash", cramcoins=0, level="Novice",
        ).model_dump()
        profile["reward_claim_keys"] = []
        profile.update({"_id": "mongo-user-1", "balance_history_revision": 0,
                        "balance_history_subject_key": subject_key("user-1")})
        self.db.users.documents[0] = profile
        self.db["cramcoin_balance_baselines"].documents[0]["balance"] = 0
        user_service = UserService(self.db)

        async def award_both():
            await asyncio.gather(
                self.service.claim_daily_quest("user-1", quest["id"]),
                user_service.update_user_stats("user-1", 1, 1, 10, 10),
            )
        run(award_both())
        self.assertEqual(self.db.users.documents[0]["cramcoins"], quest["reward_coins"] + 10)

    def test_claim_checks_user_ownership_and_current_date(self):
        daily = self.make_completed_cycle()
        with self.assertRaises(HTTPException) as caught:
            run(self.service.claim_daily_quest("other-user", daily["quests"][0]["id"]))
        self.assertEqual(caught.exception.status_code, 404)
        with patch.object(QuizService, "_utc_date", return_value="2026-12-13"):
            with self.assertRaises(HTTPException):
                run(self.service.claim_daily_quest("user-1", daily["quests"][0]["id"]))

    def test_legacy_three_quest_active_cycle_is_upgraded_without_losing_state_or_awarding_coins(self):
        legacy = {
            "_id": "legacy-id", "user_id": "user-1", "date": self.day,
            "quests": [
                {"id": "old-0", "title": "Old questions", "description": "Legacy", "quest_type": "questions", "target_value": 5, "current_progress": 5, "reward_coins": 50, "is_completed": True, "is_claimed": True, "claimed_at": "claim-time", "template_id": "legacy-questions"},
                {"id": "old-1", "title": "Old streak", "description": "Legacy", "quest_type": "streak", "target_value": 2, "current_progress": 1, "reward_coins": 25, "is_completed": False, "is_claimed": False, "template_id": "legacy-streak"},
                {"id": "old-2", "title": "Old chapters", "description": "Legacy", "quest_type": "chapters", "target_value": 2, "current_progress": 0, "reward_coins": 50, "is_completed": False, "is_claimed": False, "template_id": "legacy-chapters"},
            ],
            "completed_count": 3, "total_coins_earned": 0,
        }
        historical = {
            "_id": "historical-id", "user_id": "user-1", "date": "2026-12-11",
            "quests": [{"id": "historic", "is_completed": True, "is_claimed": False}],
        }
        historical_before = copy.deepcopy(historical)
        legacy_before = copy.deepcopy(legacy)
        db = FakeDatabase([legacy, historical])
        service = QuizService(db)
        with patch.object(QuizService, "_utc_date", return_value=self.day):
            result = run(service.get_daily_quests("user-1"))
        self.assertEqual(len(result["quests"]), 4)
        self.assertEqual(result["selection_version"], 2)
        self.assertEqual([quest["id"] for quest in result["quests"][:3]], ["old-0", "old-1", "old-2"])
        self.assertEqual(db.daily_quests.documents[0]["quests"][:3], legacy_before["quests"])
        self.assertTrue(result["quests"][0]["is_claimed"])
        self.assertEqual(result["quests"][0]["claimed_at"], "claim-time")
        self.assertEqual(len({quest["template_id"] for quest in result["quests"]}), 4)
        self.assertEqual(len({service._canonical_quest_type(quest["quest_type"]) for quest in result["quests"]}), 4)
        self.assertEqual(result["milestone"]["progress_percent"], 25)
        self.assertFalse(result["milestone"]["can_claim"])
        self.assertEqual(db.users.documents[0]["cramcoins"], 0)
        self.assertEqual(db.users.documents[0]["reward_claim_keys"], [])
        self.assertEqual(db.daily_quests.documents[1], historical_before)

    def test_legacy_upgrade_repeated_and_concurrent_reads_keep_one_fourth_quest(self):
        legacy = {
            "_id": "legacy-id", "user_id": "user-1", "date": self.day,
            "quests": [
                {"id": "old-0", "title": "Old questions", "quest_type": "questions", "target_value": 5, "current_progress": 2, "reward_coins": 50, "is_completed": False, "is_claimed": False, "template_id": "legacy-questions"},
                {"id": "old-1", "title": "Old streak", "quest_type": "streak", "target_value": 1, "current_progress": 0, "reward_coins": 25, "is_completed": False, "is_claimed": False, "template_id": "legacy-streak"},
                {"id": "old-2", "title": "Old chapters", "quest_type": "chapters", "target_value": 1, "current_progress": 0, "reward_coins": 50, "is_completed": False, "is_claimed": False, "template_id": "legacy-chapters"},
            ],
        }
        db = FakeDatabase([legacy])
        service = QuizService(db)
        async def concurrent_reads():
            return await asyncio.gather(
                service.get_daily_quests("user-1"),
                service.get_daily_quests("user-1"),
            )
        with patch.object(QuizService, "_utc_date", return_value=self.day), patch(
            "services.quiz_service.random.choice", side_effect=lambda pool: pool[0]
        ):
            first, second = run(concurrent_reads())
            repeated = run(service.get_daily_quests("user-1"))
        self.assertEqual(len(db.daily_quests.documents), 1)
        self.assertEqual([len(result["quests"]) for result in (first, second, repeated)], [4, 4, 4])
        quest_ids = [quest["id"] for quest in db.daily_quests.documents[0]["quests"]]
        self.assertEqual(len(quest_ids), len(set(quest_ids)))
        self.assertEqual(
            [quest["id"] for quest in first["quests"]],
            [quest["id"] for quest in second["quests"]],
        )
        self.assertEqual(db.users.documents[0]["cramcoins"], 0)

    def test_legacy_completion_claims_enable_milestone_only_after_fourth_completion(self):
        legacy = {
            "_id": "legacy-id", "user_id": "user-1", "date": self.day,
            "quests": [
                {"id": f"old-{n}", "title": f"Old {n}", "description": "Legacy", "quest_type": f"legacy-{n}", "target_value": 1, "current_progress": 1, "reward_coins": 1, "is_completed": True, "is_claimed": n == 0, "template_id": f"legacy-{n}"}
                for n in range(3)
            ],
        }
        db = FakeDatabase([legacy])
        service = QuizService(db)
        with patch.object(QuizService, "_utc_date", return_value=self.day), patch(
            "services.quiz_service.random.choice", side_effect=lambda pool: pool[0]
        ):
            result = run(service.get_daily_quests("user-1"))
        self.assertEqual(result["milestone"]["progress_percent"], 75)
        self.assertFalse(result["milestone"]["can_claim"])
        fourth_id = result["quests"][3]["id"]
        daily = db.daily_quests.documents[0]
        fourth = next(quest for quest in daily["quests"] if quest["id"] == fourth_id)
        fourth["current_progress"] = fourth["target_value"]
        fourth["is_completed"] = True
        result = run(service.get_daily_quests("user-1"))
        self.assertEqual(result["milestone"]["progress_percent"], 100)
        self.assertTrue(result["milestone"]["can_claim"])

    def test_old_completed_quests_are_not_assumed_claimed(self):
        daily = self.make_completed_cycle()
        daily["selection_version"] = 1
        for quest in daily["quests"]:
            quest.pop("is_claimed", None)
        response = run(self.service.get_daily_quests("user-1"))
        self.assertEqual({quest["status"] for quest in response["quests"]}, {"completed"})
        self.assertTrue(all(quest["can_claim"] for quest in response["quests"]))

    def test_claim_routes_require_existing_bearer_identity_and_legacy_progress_is_disabled(self):
        from fastapi.routing import APIRoute
        claim_paths = {
            "/api/quiz/daily-quests/{quest_id}/claim",
            "/api/quiz/daily-quests/bonus/claim",
        }
        import server
        routes = {
            route.path: route for route in server.app.routes
            if isinstance(route, APIRoute) and route.path in claim_paths
        }
        self.assertEqual(set(routes), claim_paths)
        for route in routes.values():
            self.assertIn(get_current_user_id, {item.call for item in route.dependant.dependencies})
        with self.assertRaises(HTTPException) as caught:
            run(quiz_routes.update_quest_progress("correct_questions", 100, "user-1", self.service))
        self.assertEqual(caught.exception.status_code, 410)

    def test_pending_event_can_be_replayed_without_duplicate_progress(self):
        with self.select_types("correct_questions"):
            run(self.service.get_daily_quests("user-1"))
        event = self.event("attempt-pending", correct=3)
        attempt = {"id": "attempt-pending", "user_id": "user-1", "is_completed": True, "quest_event": event, "quest_event_applied": False}
        self.db.quiz_attempts.documents.append(attempt)
        run(self.service.process_pending_quest_events("user-1"))
        run(self.service.process_pending_quest_events("user-1"))
        self.assertEqual(self.db.daily_quests.documents[0]["quests"][0]["current_progress"], 3)
        self.assertTrue(self.db.quiz_attempts.documents[0]["quest_event_applied"])

if __name__ == "__main__":
    unittest.main()
