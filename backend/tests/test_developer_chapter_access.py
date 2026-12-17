"""Isolated developer chapter-access tests using in-memory transaction fakes."""
import asyncio
import copy
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.routing import APIRoute
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from models.developer import ChapterAccessMutationRequest
from routes import developer as developer_routes
from services.chapter_access_service import DeveloperChapterAccessService
from services.quiz_service import QuizService
from services.user_service import UserService
from utils.developer_auth import require_developer
from services.balance_history_service import META_ID, subject_key


def query_matches(document, query):
    for key, expected in query.items():
        actual = document.get(key)
        if isinstance(expected, dict):
            if "$exists" in expected and ((key in document) != expected["$exists"]):
                return False
            if "$gte" in expected and (actual is None or actual < expected["$gte"]):
                return False
            if "$ne" in expected and (actual == expected["$ne"] or isinstance(actual, list) and expected["$ne"] in actual):
                return False
        elif actual != expected:
            return False
    return True


def value_matches(item, expected):
    if isinstance(expected, dict):
        return isinstance(item, dict) and all(item.get(key) == value for key, value in expected.items())
    return item == expected


class FakeCursor:
    def __init__(self, documents):
        self.documents = list(documents)

    def sort(self, field, direction):
        self.documents.sort(key=lambda doc: doc.get(field), reverse=direction < 0)
        return self

    def skip(self, count):
        self.documents = self.documents[count:]
        return self

    def limit(self, count):
        self.documents = self.documents[:count]
        return self

    async def to_list(self, length=None):
        return copy.deepcopy(self.documents[:length] if length is not None else self.documents)


class FakeCollection:
    def __init__(self, documents=(), mutation_lock=None):
        self.documents = [copy.deepcopy(doc) for doc in documents]
        self.mutation_lock = mutation_lock or asyncio.Lock()
        self.update_calls = 0

    async def find_one(self, query, projection=None, session=None):
        document = next((doc for doc in self.documents if query_matches(doc, query)), None)
        if not document:
            return None
        return copy.deepcopy(document)

    async def insert_one(self, document, session=None):
        if any(doc.get("_id") == document.get("_id") for doc in self.documents):
            raise DuplicateKeyError("duplicate record id")
        if "idempotency_key" in document and any(
            doc.get("developer_user_id") == document.get("developer_user_id")
            and doc.get("idempotency_key") == document.get("idempotency_key")
            for doc in self.documents
        ):
            raise DuplicateKeyError("duplicate request key")
        self.documents.append(copy.deepcopy(document))

    async def update_one(self, query, update, session=None):
        self.update_calls += 1
        document = next((doc for doc in self.documents if query_matches(doc, query)), None)
        if not document:
            return SimpleNamespace(matched_count=0)
        for field, value in update.get("$addToSet", {}).items():
            document.setdefault(field, [])
            if value not in document[field]:
                document[field].append(copy.deepcopy(value))
        for field, expected in update.get("$pull", {}).items():
            document[field] = [item for item in document.get(field, []) if not value_matches(item, expected)]
        document.update(copy.deepcopy(update.get("$set", {})))
        return SimpleNamespace(matched_count=1)

    async def find_one_and_update(self, query, update, projection=None, return_document=None, session=None):
        async with self.mutation_lock:
            document = next((doc for doc in self.documents if query_matches(doc, query)), None)
            if not document:
                return None
            for field, amount in update.get("$inc", {}).items():
                document[field] = document.get(field, 0) + amount
            for field, value in update.get("$addToSet", {}).items():
                document.setdefault(field, [])
                if value not in document[field]:
                    document[field].append(copy.deepcopy(value))
            document.update(copy.deepcopy(update.get("$set", {})))
            for field in update.get("$currentDate", {}):
                document[field] = datetime.now(timezone.utc)
            return copy.deepcopy(document)

    def find(self, query):
        return FakeCursor(doc for doc in self.documents if query_matches(doc, query))


class FakeSession:
    def __init__(self, database):
        self.database = database

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def with_transaction(self, callback):
        async with self.database.mutation_lock:
            snapshot = {
                name: copy.deepcopy(collection.documents)
                for name, collection in self.database.collections.items()
            }
            try:
                return await callback(self)
            except Exception:
                for name, documents in snapshot.items():
                    self.database.collections[name].documents = documents
                raise


class FakeClient:
    def __init__(self, database):
        self.database = database

    async def start_session(self):
        return FakeSession(self.database)


class FakeDatabase:
    def __init__(self, user=None, chapter=None, attempts=()):
        self.mutation_lock = asyncio.Lock()
        user = copy.deepcopy(user) if user else None
        if user:
            key = subject_key(user["id"])
            user.setdefault("_id", "mongo-user")
            user.setdefault("balance_history_revision", 0)
            user.setdefault("balance_history_subject_key", key)
        # Separate row lock avoids reacquiring the transaction-level lock
        # while the fake transaction already owns it.
        self.users = FakeCollection([user] if user else [])
        self.user_stats = FakeCollection()
        self.chapters = FakeCollection([chapter] if chapter else [])
        self.subjects = FakeCollection([{"id": chapter.get("subject_id"), "is_active": True}] if chapter else [])
        self.quiz_attempts = FakeCollection(attempts)
        self.developer_chapter_access_ledger = FakeCollection(mutation_lock=self.mutation_lock)
        self.collections = {
            "users": self.users,
            "user_stats": self.user_stats,
            "chapters": self.chapters,
            "subjects": self.subjects,
            "quiz_attempts": self.quiz_attempts,
            "developer_chapter_access_ledger": self.developer_chapter_access_ledger,
            "balance_history_meta": FakeCollection([{"_id": META_ID, "status": "active",
                "coverage_start": datetime(2020, 1, 1, tzinfo=timezone.utc)}]),
            "cramcoin_balance_baselines": FakeCollection([{
                "_id": subject_key(user["id"]), "user_id": user["id"],
                "subject_key": subject_key(user["id"]), "balance": user.get("cramcoins", 0),
                "revision": 0, "captured_at": datetime(2020, 1, 1, tzinfo=timezone.utc),
                "is_active": user.get("is_active", True), "mongo_id": user["_id"],
            }] if user else []),
            "cramcoin_balance_events": FakeCollection(),
        }
        self.client = FakeClient(self)

    def __getitem__(self, name):
        if name not in self.collections:
            self.collections[name] = FakeCollection()
        return self.collections[name]


class DeveloperChapterAccessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.developer_id = str(uuid4())
        self.user_id = str(uuid4())
        self.chapter_id = str(uuid4())
        self.attempt = {"id": "historical-attempt", "user_id": self.user_id, "is_completed": True}
        self.db = FakeDatabase(
            user={"id": self.user_id, "is_active": True, "cramcoins": 300, "unlocked_chapters": [], "chapter_entitlements": []},
            chapter={"id": self.chapter_id, "subject_id": "subject-1", "is_active": True, "is_locked": True, "unlock_cost": 200},
            attempts=[self.attempt],
        )
        self.access = DeveloperChapterAccessService(self.db)

    def request(self, chapter_id=None, reason="Approved individual access grant", key=None):
        return ChapterAccessMutationRequest(
            chapter_id=chapter_id or self.chapter_id,
            reason=reason,
            idempotency_key=key or str(uuid4()),
        )

    async def change(self, operation, request=None):
        return await self.access.change_access(
            self.developer_id, self.user_id, self.chapter_id, operation, request or self.request()
        )

    async def test_grant_locked_chapter_is_idempotent_without_coin_or_purchase_writes(self):
        request = self.request()
        first = await self.change("grant", request)
        replay = await self.change("grant", request)
        user = self.db.users.documents[0]
        self.assertEqual(first["outcome"], "granted")
        self.assertEqual(replay, first)
        self.assertEqual(user["cramcoins"], 300)
        self.assertEqual(user["unlocked_chapters"], [self.chapter_id])
        self.assertEqual(user["chapter_entitlements"][0]["source"], "developer_grant")
        self.assertEqual(len(self.db.developer_chapter_access_ledger.documents), 1)
        self.assertEqual(len(self.db.quiz_attempts.documents), 1)

    async def test_duplicate_grant_with_new_key_is_noop_and_does_not_duplicate_entitlement(self):
        await self.change("grant")
        result = await self.change("grant")
        self.assertEqual(result["outcome"], "already_granted")
        self.assertEqual(len(self.db.users.documents[0]["chapter_entitlements"]), 1)
        self.assertEqual(self.db.users.documents[0]["unlocked_chapters"], [self.chapter_id])

    async def test_concurrent_duplicate_grants_create_one_entitlement(self):
        request = self.request()
        results = await asyncio.gather(
            self.change("grant", request),
            self.change("grant", request),
        )
        self.assertEqual(results[0], results[1])
        self.assertEqual(len(self.db.users.documents[0]["chapter_entitlements"]), 1)
        self.assertEqual(len(self.db.developer_chapter_access_ledger.documents), 1)

    async def test_key_reuse_with_different_operation_payload_conflicts(self):
        key = str(uuid4())
        await self.change("grant", self.request(key=key))
        with self.assertRaises(HTTPException) as caught:
            await self.change("revoke", self.request(key=key))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(len(self.db.developer_chapter_access_ledger.documents), 1)

    async def test_missing_inactive_user_and_missing_chapter_are_reported_and_audited(self):
        request = self.request()
        missing_user = await self.access.change_access(
            self.developer_id, "missing-user", self.chapter_id, "grant", request
        )
        self.assertEqual(missing_user["outcome"], "target_unavailable")
        self.db.users.documents[0]["is_active"] = False
        inactive = await self.change("grant")
        self.assertEqual(inactive["outcome"], "target_unavailable")

        self.db.users.documents[0]["is_active"] = True
        missing_chapter = await self.access.change_access(
            self.developer_id, self.user_id, "missing-chapter", "grant", self.request("missing-chapter")
        )
        self.assertEqual(missing_chapter["outcome"], "chapter_not_found")
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 300)

    async def test_revoke_grant_removes_only_developer_entitlement_without_refund(self):
        await self.change("grant")
        before_attempts = copy.deepcopy(self.db.quiz_attempts.documents)
        request = self.request(reason="Remove temporary developer access")
        result = await self.change("revoke", request)
        replay = await self.change("revoke", request)
        user = self.db.users.documents[0]
        self.assertEqual(result["outcome"], "revoked")
        self.assertEqual(replay, result)
        self.assertEqual(user["unlocked_chapters"], [])
        self.assertEqual(user["chapter_entitlements"], [])
        self.assertEqual(user["cramcoins"], 300)
        self.assertEqual(self.db.quiz_attempts.documents, before_attempts)

    async def test_purchased_entitlement_cannot_be_revoked(self):
        self.db.users.documents[0]["unlocked_chapters"] = [self.chapter_id]
        self.db.users.documents[0]["chapter_entitlements"] = [{
            "entitlement_id": "purchase-1", "chapter_id": self.chapter_id,
            "source": "purchase", "created_at": datetime.now(timezone.utc),
        }]
        result = await self.change("revoke")
        self.assertEqual(result["outcome"], "protected_purchased_access")
        self.assertEqual(self.db.users.documents[0]["unlocked_chapters"], [self.chapter_id])
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 300)

    async def test_legacy_access_is_protected_and_grant_revoke_preserves_it(self):
        user = self.db.users.documents[0]
        user["unlocked_chapters"] = [self.chapter_id]
        rejected = await self.change("revoke")
        self.assertEqual(rejected["outcome"], "protected_legacy_access")

        granted = await self.change("grant")
        self.assertEqual(granted["outcome"], "granted")
        self.assertTrue(user["chapter_entitlements"][0]["legacy_access_preserved"])
        revoked = await self.change("revoke", self.request(reason="Remove developer-only grant"))
        self.assertEqual(revoked["outcome"], "revoked")
        self.assertEqual(user["unlocked_chapters"], [self.chapter_id])
        self.assertEqual(user["chapter_entitlements"], [])

    async def test_revoke_without_access_is_audited_noop(self):
        result = await self.change("revoke")
        self.assertEqual(result["outcome"], "no_access_to_revoke")
        self.assertEqual(self.db.users.documents[0]["unlocked_chapters"], [])
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 300)

    async def test_free_to_locked_policy_does_not_create_free_access_records(self):
        self.db.chapters.documents[0]["is_locked"] = False
        user = self.db.users.documents[0]
        self.assertEqual(user["unlocked_chapters"], [])
        self.assertEqual(user["chapter_entitlements"], [])
        self.db.chapters.documents[0]["is_locked"] = True
        quiz = QuizService(SimpleNamespace(
            subjects=FakeCollection([{"id": "subject-1", "is_active": True}]),
            chapters=self.db.chapters,
            users=self.db.users,
            questions=FakeCollection(),
            quiz_attempts=self.db.quiz_attempts,
            daily_quests=FakeCollection(),
        ))
        with self.assertRaises(HTTPException) as caught:
            await quiz.start_quiz(self.user_id, "subject-1", self.chapter_id)
        self.assertEqual(caught.exception.status_code, 403)

    async def test_explicit_entitlement_remains_authoritative_for_quiz_start(self):
        user = self.db.users.documents[0]
        user["chapter_entitlements"] = [{
            "entitlement_id": "grant-1", "chapter_id": self.chapter_id,
            "source": "developer_grant", "created_at": datetime.now(timezone.utc),
        }]
        question = {
            "id": "q1", "subject_id": "subject-1", "chapter_id": self.chapter_id,
            "question": "Question?", "options": ["A", "B"], "correct_answer": 0,
            "points": 1, "time_limit": 10, "difficulty": "Easy", "is_active": True,
        }
        attempts = FakeCollection()
        quiz = QuizService(SimpleNamespace(
            subjects=FakeCollection([{"id": "subject-1", "is_active": True, "name": "Subject"}]),
            chapters=self.db.chapters,
            users=self.db.users,
            questions=FakeCollection([question]),
            quiz_attempts=attempts,
            daily_quests=FakeCollection(),
        ))
        result = await quiz.start_quiz(self.user_id, "subject-1", self.chapter_id)
        self.assertTrue(result["attempt_id"])
        self.assertEqual(len(attempts.documents), 1)

    async def test_global_free_chapter_remains_accessible_without_user_entitlement(self):
        self.db.chapters.documents[0]["is_locked"] = False
        question = {
            "id": "q1", "subject_id": "subject-1", "chapter_id": self.chapter_id,
            "question": "Question?", "options": ["A", "B"], "correct_answer": 0,
            "points": 1, "time_limit": 10, "difficulty": "Easy", "is_active": True,
        }
        attempts = FakeCollection()
        quiz = QuizService(SimpleNamespace(
            subjects=FakeCollection([{"id": "subject-1", "is_active": True, "name": "Subject"}]),
            chapters=self.db.chapters,
            users=self.db.users,
            questions=FakeCollection([question]),
            quiz_attempts=attempts,
            daily_quests=FakeCollection(),
        ))
        result = await quiz.start_quiz(self.user_id, "subject-1", self.chapter_id)
        self.assertTrue(result["attempt_id"])
        self.assertEqual(self.db.users.documents[0]["unlocked_chapters"], [])

    async def test_concurrent_purchase_and_developer_grant_charge_at_most_once(self):
        user_service = UserService(self.db)
        quiz_service = SimpleNamespace(chapters_collection=self.db.chapters, subjects_collection=self.db.subjects)
        grant_request = self.request()

        async def race():
            with patch("services.quiz_service.get_quiz_service", new=AsyncMock(return_value=quiz_service)):
                return await asyncio.gather(
                    user_service.unlock_chapter(self.user_id, self.chapter_id),
                    self.access.change_access(
                        self.developer_id, self.user_id, self.chapter_id, "grant", grant_request
                    ),
                )

        purchase_result, grant_result = await race()
        user = self.db.users.documents[0]
        self.assertEqual(purchase_result["status"], "success")
        self.assertIn(grant_result["outcome"], {"granted", "already_purchased"})
        self.assertEqual(user["unlocked_chapters"], [self.chapter_id])
        self.assertEqual(len(user["chapter_entitlements"]), 1)
        self.assertIn(user["chapter_entitlements"][0]["source"], {"purchase", "developer_grant"})
        self.assertIn(user["cramcoins"], {100, 300})

    async def test_routes_are_developer_protected_and_history_is_read_only(self):
        routes = [
            route for route in developer_routes.router.routes
            if isinstance(route, APIRoute) and ("chapter-grants" in route.path or "chapter-access-history" in route.path)
        ]
        self.assertEqual({(route.path, tuple(sorted(route.methods))) for route in routes}, {
            ("/users/{user_id}/chapter-grants", ("POST",)),
            ("/users/{user_id}/chapter-grants/{chapter_id}", ("DELETE",)),
            ("/users/{user_id}/chapter-access-history", ("GET",)),
        })
        for route in routes:
            self.assertIn(require_developer, {dependency.call for dependency in route.dependant.dependencies})


if __name__ == "__main__":
    unittest.main()
