"""Isolated chapter-unlock tests backed only by in-memory collection fakes."""
import asyncio
import copy
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pymongo import ReturnDocument

from routes import quiz as quiz_routes
from services.user_service import ChapterUnlockError, UserService
from services.balance_history_service import META_ID, subject_key


def matches(document, query):
    for field, expected in query.items():
        actual = document.get(field)
        if isinstance(expected, dict):
            if "$gte" in expected and (actual is None or actual < expected["$gte"]):
                return False
            if "$ne" in expected and (
                actual == expected["$ne"]
                or isinstance(actual, list) and expected["$ne"] in actual
            ):
                return False
            if "$exists" in expected and ((field in document) != expected["$exists"]):
                return False
        elif actual != expected:
            return False
    return True


class FakeCollection:
    def __init__(self, documents=(), update_barrier=False):
        self.documents = [copy.deepcopy(document) for document in documents]
        self.mutation_lock = asyncio.Lock()
        self.arrival_lock = asyncio.Lock()
        self.update_barrier = update_barrier
        self.update_arrivals = 0
        self.both_updates_ready = asyncio.Event()
        self.update_calls = 0
        self.find_one_calls = 0
        self.fail_find_one = False
        self.atomic_failure = None
        self.atomic_return_document = None

    async def find_one(self, query, projection=None, **_kwargs):
        self.find_one_calls += 1
        if self.fail_find_one:
            raise RuntimeError("simulated read failure")
        document = next((doc for doc in self.documents if matches(doc, query)), None)
        if document is None or projection is None:
            return copy.deepcopy(document)
        return {
            key: copy.deepcopy(document[key])
            for key, enabled in projection.items()
            if enabled and key in document
        }

    async def insert_one(self, document, **_kwargs):
        self.documents.append(copy.deepcopy(document))

    async def find_one_and_update(self, query, update, **kwargs):
        self.update_calls += 1
        self.atomic_return_document = kwargs.get("return_document")
        if self.update_barrier:
            async with self.arrival_lock:
                self.update_arrivals += 1
                if self.update_arrivals == 2:
                    self.both_updates_ready.set()
            await self.both_updates_ready.wait()

        if self.atomic_failure == "before":
            raise RuntimeError("simulated command failure before mutation")

        async with self.mutation_lock:
            document = next((doc for doc in self.documents if matches(doc, query)), None)
            if document is None:
                return None
            for field, amount in update.get("$inc", {}).items():
                document[field] = document.get(field, 0) + amount
            for field, value in update.get("$addToSet", {}).items():
                document.setdefault(field, [])
                if value not in document[field]:
                    document[field].append(value)
            document.update(copy.deepcopy(update.get("$set", {})))
            for field in update.get("$currentDate", {}):
                document[field] = datetime.now(timezone.utc)
            returned = copy.deepcopy(document)

        if self.atomic_failure == "after":
            raise RuntimeError("simulated response loss after mutation")
        return returned


class FakeDb:
    def __init__(self, users):
        self.users = users
        key = users.documents[0]["balance_history_subject_key"]
        self.collections = {
            "users": users,
            "user_stats": FakeCollection(),
            "balance_history_meta": FakeCollection([{"_id": META_ID, "status": "active",
                "coverage_start": datetime(2020, 1, 1, tzinfo=timezone.utc)}]),
            "cramcoin_balance_baselines": FakeCollection([{"_id": key, "user_id": "user-1",
                "subject_key": key, "balance": users.documents[0]["cramcoins"], "revision": 0,
                "captured_at": datetime(2020, 1, 1, tzinfo=timezone.utc), "is_active": True,
                "mongo_id": "mongo-user-1"}]),
            "cramcoin_balance_events": FakeCollection(),
        }
        self.user_stats = self.collections["user_stats"]
        self.lock = asyncio.Lock()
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
        async with self.db.lock:
            before = {name: copy.deepcopy(coll.documents) for name, coll in self.db.collections.items()}
            try:
                return await callback(self)
            except Exception:
                for name, rows in before.items(): self.db.collections[name].documents = rows
                raise


class FakeClient:
    def __init__(self, db): self.db = db
    async def start_session(self): return FakeSession(self.db)


class ChapterUnlockTests(unittest.IsolatedAsyncioTestCase):
    def make_service(self, balance=100, locked=True, active=True, unlocked=None, update_barrier=False):
        user = {
            "_id": "mongo-user-1",
            "id": "user-1",
            "is_active": True,
            "cramcoins": balance,
            "level": "Silver",
            "level_progression_points": 2_500,
            "level_baseline": "Silver",
            "level_baseline_points": 2_500,
            "unlocked_chapters": list(unlocked or []),
            "balance_history_revision": 0,
            "balance_history_subject_key": subject_key("user-1"),
        }
        self.users = FakeCollection([user], update_barrier=update_barrier)
        self.chapters = FakeCollection([{
            "id": "chapter-1",
            "subject_id": "subject-1",
            "is_active": active,
            "is_locked": locked,
            "unlock_cost": 75,
        }])
        self.db = FakeDb(self.users)
        self.service = UserService(self.db)
        self.quiz_service = SimpleNamespace(
            chapters_collection=self.chapters,
            subjects_collection=FakeCollection([{"id": "subject-1", "is_active": True}]),
        )
        return self.service

    def quiz_service_patch(self):
        return patch(
            "services.quiz_service.get_quiz_service",
            new=AsyncMock(return_value=self.quiz_service),
        )

    async def test_success_returns_atomic_post_update_balance_without_followup_read(self):
        service = self.make_service()
        with self.quiz_service_patch():
            result = await service.unlock_chapter("user-1", "chapter-1")

        self.assertEqual(result, {"status": "success", "balance": 25, "already_unlocked": False})
        self.assertGreaterEqual(self.users.find_one_calls, 1)
        self.assertEqual(self.users.atomic_return_document, ReturnDocument.AFTER)
        self.assertEqual(self.users.documents[0]["unlocked_chapters"], ["chapter-1"])
        self.assertEqual(self.users.documents[0]["level"], "Silver")
        event = self.db["cramcoin_balance_events"].documents[0]
        self.assertEqual((event["before_balance"], event["after_balance"], event["delta"]), (100, 25, -75))
        self.assertEqual(event["event_type"], "chapter_purchase")

    async def test_already_unlocked_returns_balance_without_deduction(self):
        service = self.make_service(balance=25, unlocked=["chapter-1"])
        with self.quiz_service_patch():
            result = await service.unlock_chapter("user-1", "chapter-1")

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["balance"], 25)
        self.assertTrue(result["already_unlocked"])
        self.assertEqual(self.users.documents[0]["cramcoins"], 25)
        self.assertEqual(self.users.documents[0]["unlocked_chapters"], ["chapter-1"])
        self.assertEqual(self.users.documents[0]["level"], "Silver")

    async def test_insufficient_balance_is_distinguished_without_writing(self):
        service = self.make_service(balance=74)
        with self.quiz_service_patch():
            result = await service.unlock_chapter("user-1", "chapter-1")

        self.assertEqual(result["status"], "insufficient_balance")
        self.assertEqual(self.users.documents[0]["cramcoins"], 74)
        self.assertEqual(self.users.documents[0]["unlocked_chapters"], [])

    async def test_concurrent_duplicate_requests_charge_once(self):
        service = self.make_service()
        with self.quiz_service_patch():
            results = await asyncio.gather(
                service.unlock_chapter("user-1", "chapter-1"),
                service.unlock_chapter("user-1", "chapter-1"),
            )

        self.assertEqual([result["status"] for result in results], ["success", "success"])
        self.assertEqual(self.users.documents[0]["cramcoins"], 25)
        self.assertEqual(self.users.documents[0]["unlocked_chapters"], ["chapter-1"])

    async def test_database_failure_before_purchase_update_is_definite_service_error(self):
        service = self.make_service()
        self.chapters.fail_find_one = True
        with self.quiz_service_patch():
            with self.assertRaises(ChapterUnlockError) as caught:
                await service.unlock_chapter("user-1", "chapter-1")

        self.assertFalse(caught.exception.outcome_uncertain)
        self.assertEqual(self.users.update_calls, 0)
        self.assertEqual(self.users.documents[0]["cramcoins"], 100)

    async def test_atomic_command_exception_before_mutation_is_uncertain(self):
        service = self.make_service()
        self.users.atomic_failure = "before"
        with self.quiz_service_patch():
            with self.assertRaises(ChapterUnlockError) as caught:
                await service.unlock_chapter("user-1", "chapter-1")

        self.assertTrue(caught.exception.outcome_uncertain)
        self.assertEqual(self.users.documents[0]["cramcoins"], 100)

    async def test_exception_after_commit_reconciles_to_success_and_current_balance(self):
        service = self.make_service()
        self.users.atomic_failure = "after"
        with self.quiz_service_patch():
            with self.assertRaises(ChapterUnlockError) as caught:
                await service.unlock_chapter("user-1", "chapter-1")

        self.assertTrue(caught.exception.outcome_uncertain)
        self.assertEqual(self.users.documents[0]["cramcoins"], 100)
        self.assertEqual(self.users.documents[0]["unlocked_chapters"], [])
        self.assertEqual(self.users.update_calls, 1)

    async def test_reconciliation_read_failure_returns_uncertain_without_retry(self):
        service = self.make_service()
        self.users.atomic_failure = "after"
        self.users.fail_find_one = True
        with self.quiz_service_patch():
            with self.assertRaises(ChapterUnlockError) as caught:
                await service.unlock_chapter("user-1", "chapter-1")

        self.assertTrue(caught.exception.outcome_uncertain)
        self.assertEqual(self.users.update_calls, 0)
        self.assertEqual(self.users.documents[0]["cramcoins"], 100)
        self.assertEqual(self.users.documents[0]["unlocked_chapters"], [])

    async def test_inactive_chapter_is_unavailable(self):
        service = self.make_service(active=False)
        with self.quiz_service_patch():
            result = await service.unlock_chapter("user-1", "chapter-1")
        self.assertEqual(result["status"], "chapter_unavailable")
        self.assertEqual(self.users.update_calls, 0)

    async def test_inactive_parent_subject_is_unavailable(self):
        service = self.make_service()
        self.quiz_service.subjects_collection.documents[0]["is_active"] = False
        with self.quiz_service_patch():
            result = await service.unlock_chapter("user-1", "chapter-1")
        self.assertEqual(result["status"], "chapter_unavailable")
        self.assertEqual(self.users.update_calls, 0)

    async def test_route_preserves_success_response_without_profile_read(self):
        class Service:
            async def unlock_chapter(self, _user_id, _chapter_id):
                return {"status": "success", "balance": 25, "already_unlocked": False}

            async def get_user_by_id(self, _user_id):
                raise AssertionError("Route must not perform a post-purchase profile read")

        response = await quiz_routes.unlock_chapter("chapter-1", "user-1", Service())
        self.assertEqual(response, {
            "message": "Chapter unlocked successfully",
            "chapter_id": "chapter-1",
            "balance": 25,
        })

    async def test_route_maps_insufficient_balance_to_specific_client_error(self):
        class Service:
            async def unlock_chapter(self, _user_id, _chapter_id):
                return {"status": "insufficient_balance"}

        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as caught:
            await quiz_routes.unlock_chapter("chapter-1", "user-1", Service())
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn("Insufficient Cramcoins", caught.exception.detail)


if __name__ == "__main__":
    unittest.main()
