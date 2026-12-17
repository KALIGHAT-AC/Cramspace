"""Isolated tests for read-only developer user inspection."""
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.routing import APIRoute

from routes import developer as developer_routes
from models.developer import ChapterAccessAuditHistory
from services.developer_user_inspection_service import DeveloperUserInspectionService
from services.chapter_access_service import DeveloperChapterAccessService
from services.balance_history_service import event_key
from utils.developer_auth import require_developer


class Cursor:
    def __init__(self, rows):
        self.rows = list(rows)

    def sort(self, *_args):
        return self

    def skip(self, count):
        self.rows = self.rows[count:]
        return self

    def limit(self, count):
        self.rows = self.rows[:count]
        return self

    async def to_list(self, length=None):
        return self.rows if length is None else self.rows[:length]

    def __aiter__(self):
        self._iterator = iter(self.rows)
        return self

    async def __anext__(self):
        try:
            return next(self._iterator)
        except StopIteration:
            raise StopAsyncIteration


class FakeDatabase(SimpleNamespace):
    def __getitem__(self, collection_name):
        return getattr(self, collection_name)


class DeveloperUserInspectionTests(unittest.IsolatedAsyncioTestCase):
    def make_db(self):
        users = SimpleNamespace()
        users.count_documents = AsyncMock(return_value=1)
        users.find = lambda query, projection=None: Cursor([{
            "id": "user-1", "in_game_name": "Student", "email": "student@example.invalid",
            "created_at": "created", "cramcoins": 50, "level": "Novice",
            "password_hash": "must-not-leak", "refresh_token": "must-not-leak",
        }])
        users.find_one = AsyncMock(return_value={
            "id": "user-1", "in_game_name": "Student", "email": "student@example.invalid",
            "created_at": "created", "join_date": "joined", "cramcoins": 50, "level": "Novice",
            "is_active": True, "total_questions": 10, "correct_answers": 8, "achievements": [],
            "unlocked_chapters": ["chapter-legacy"], "chapter_entitlements": [], "reward_claim_keys": [],
            "password_hash": "must-not-leak", "refresh_token": "must-not-leak",
        })
        attempts = SimpleNamespace()
        attempts.aggregate = lambda _pipeline: Cursor([{"_id": "user-1", "count": 3}])
        attempts.count_documents = AsyncMock(return_value=1)
        attempts.find = lambda _query, projection=None: Cursor([{
            "id": "attempt-1", "user_id": "user-1", "is_completed": True,
            "started_at": "start", "completed_at": "done", "chapter_id": "chapter-1",
            "subject_id": "subject-1", "question_snapshots": [{"id": "q1", "version": 2}],
            "result": {"correct_answers": 1, "cramcoins_earned": 5, "bonus_coins": 0, "answers": [{"question_id": "q1"}]},
        }, {
            "id": "legacy-1", "user_id": "user-1", "is_completed": False,
            "started_at": "start", "chapter_id": "chapter-1", "subject_id": "subject-1",
            "question_ids": ["q1"],
        }])
        chapters = SimpleNamespace(find=lambda *_args: Cursor([{"id": "chapter-1", "name": "Chapter"}]))
        subjects = SimpleNamespace(find=lambda *_args: Cursor([{"id": "subject-1", "name": "Subject"}]))
        db = FakeDatabase(
            users=users, user_stats=SimpleNamespace(find=lambda *_args: Cursor([])),
            quiz_attempts=attempts, daily_quests=SimpleNamespace(find=lambda *_args: Cursor([])),
            quest_reward_ledger=SimpleNamespace(find=lambda *_args: Cursor([]), count_documents=AsyncMock(return_value=0)),
            developer_cramcoin_adjustments=SimpleNamespace(find=lambda *_args: Cursor([]), count_documents=AsyncMock(return_value=0)),
            cramcoin_balance_events=SimpleNamespace(find=lambda query: Cursor([
                row for row in getattr(db, "balance_event_rows", [])
                if row.get("_id") in query.get("_id", {}).get("$in", [])
            ])),
            developer_chapter_access_ledger=SimpleNamespace(find=lambda *_args: Cursor([])),
            subjects=subjects, chapters=chapters,
        )
        return db

    async def test_directory_uses_whitelisted_projection_and_reports_pagination(self):
        db = self.make_db()
        service = DeveloperUserInspectionService(db)
        result = await service.list_users(limit=10, skip=0, search="Stu", sort_by="username")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["username"], "Student")
        self.assertNotIn("password_hash", result["items"][0])
        self.assertNotIn("refresh_token", result["items"][0])

    async def test_quiz_history_distinguishes_snapshot_and_legacy_without_reconstruction(self):
        service = DeveloperUserInspectionService(self.make_db())
        result = await service.get_quiz_history("user-1")
        self.assertEqual(result["items"][0]["snapshot_status"], "snapshot_based")
        self.assertEqual(result["items"][0]["question_versions"], [{"question_id": "q1", "version": 2}])
        self.assertEqual(result["items"][1]["snapshot_status"], "legacy_no_start_snapshot")
        self.assertEqual(result["items"][1]["result_status"], "no_stored_completed_result")

    async def test_user_overview_labels_unavailable_fields_and_never_returns_auth_secrets(self):
        service = DeveloperUserInspectionService(self.make_db())
        result = await service.get_user("user-1")
        self.assertEqual(result["cramcoins"]["balance"], 50)
        self.assertFalse(result["cramcoins"]["experience"]["available"])
        self.assertEqual(result["chapter_access"]["legacy_unknown"][0]["provenance"], "unknown")
        self.assertNotIn("password_hash", str(result))
        self.assertNotIn("refresh_token", str(result))

    async def test_cramcoin_history_marks_quiz_values_as_unverified(self):
        service = DeveloperUserInspectionService(self.make_db())
        result = await service.get_cramcoin_history("user-1")
        quiz = next(item for item in result["items"] if item["event_type"] == "quiz_reward_from_stored_result")
        self.assertFalse(quiz["balance_effect_confirmed"])
        self.assertIsNone(quiz["resulting_balance"])
        self.assertFalse(result["history_completeness"]["complete_balance_ledger"])

    async def test_cramcoin_history_matches_transactional_quiz_balance_event(self):
        db = self.make_db()
        db.balance_event_rows = [{
            "_id": event_key("user-1", "quiz_reward", "quiz:attempt-1"),
            "user_id": "user-1",
            "event_type": "quiz_reward",
            "source_id": event_key("user-1", "quiz_reward", "attempt-1"),
            "before_balance": 0,
            "after_balance": 5,
            "delta": 5,
            "revision": 1,
            "occurred_at": datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc),
        }]

        result = await DeveloperUserInspectionService(db).get_cramcoin_history("user-1")
        quiz = next(item for item in result["items"] if item["event_type"] == "quiz_reward_from_stored_result")

        self.assertTrue(quiz["balance_effect_confirmed"])
        self.assertEqual(quiz["previous_balance"], 0)
        self.assertEqual(quiz["resulting_balance"], 5)
        self.assertEqual(quiz["balance_revision"], 1)
        self.assertEqual(quiz["occurred_at"], datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc))
        self.assertEqual(quiz["evidence"], "transactional_quiz_balance_event")

    async def test_quiz_balance_event_with_wrong_source_or_delta_remains_unverified(self):
        db = self.make_db()
        db.balance_event_rows = [{
            "_id": event_key("user-1", "quiz_reward", "quiz:attempt-1"),
            "user_id": "user-1",
            "event_type": "quiz_reward",
            # The raw attempt ID and idempotency event ID are not interchangeable.
            "source_id": event_key("user-1", "quiz_reward", "quiz:attempt-1"),
            "before_balance": 0,
            "after_balance": 6,
            "delta": 6,
            "revision": 1,
        }]

        result = await DeveloperUserInspectionService(db).get_cramcoin_history("user-1")
        quiz = next(item for item in result["items"] if item["event_type"] == "quiz_reward_from_stored_result")

        self.assertFalse(quiz["balance_effect_confirmed"])
        self.assertIsNone(quiz["previous_balance"])
        self.assertIsNone(quiz["resulting_balance"])
        self.assertEqual(quiz["evidence"], "completed_attempt_result_only; no matching per-quiz balance ledger")

    async def test_chapter_history_combines_ledger_and_unknown_legacy_access(self):
        db = self.make_db()
        ledger = SimpleNamespace(
            count_documents=AsyncMock(return_value=0),
            find=lambda *_args: Cursor([]),
        )
        db.developer_chapter_access_ledger = ledger
        db.users.find_one.return_value = {
            "id": "user-1", "unlocked_chapters": ["chapter-1"], "chapter_entitlements": [],
        }
        history = await DeveloperChapterAccessService(db).get_history("user-1")
        self.assertEqual(history["total"], 1)
        self.assertEqual(history["items"][0]["operation"], "legacy_access")
        self.assertEqual(history["items"][0]["entitlement_source"], "unknown")
        self.assertEqual(ChapterAccessAuditHistory(**history).items[0].chapter_name, "Chapter")

    def test_all_new_inspection_routes_require_developer_dependency(self):
        expected = {
            "/users", "/users/{user_id}", "/users/{user_id}/quiz-history",
            "/users/{user_id}/cramcoin-history",
        }
        routes = [route for route in developer_routes.router.routes if isinstance(route, APIRoute) and route.path in expected and "GET" in route.methods]
        self.assertEqual({route.path for route in routes}, expected)
        for route in routes:
            self.assertEqual(route.methods, {"GET"})
            self.assertIn(require_developer, {dependency.call for dependency in route.dependant.dependencies})


if __name__ == "__main__":
    unittest.main()
