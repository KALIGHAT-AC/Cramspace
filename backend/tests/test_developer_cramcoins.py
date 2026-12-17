"""Isolated developer coin-adjustment tests with fake transaction semantics."""
import asyncio
import copy
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import HTTPException
from fastapi.routing import APIRoute
from pymongo.errors import DuplicateKeyError

from models.developer import CramcoinAdjustmentRequest
from routes import developer as developer_routes
from services.developer_service import DeveloperService
from services.user_service import UserService
from services.balance_history_service import META_ID, subject_key
from utils.developer_auth import require_developer


def matches(document, query):
    for key, expected in query.items():
        actual = document.get(key)
        if isinstance(expected, dict):
            if "$exists" in expected and ((key in document) != expected["$exists"]):
                return False
            if "$exists" in expected and ((key in document) != expected["$exists"]):
                return False
            if "$gte" in expected and (actual is None or actual < expected["$gte"]):
                return False
            if "$not" in expected:
                element_match = expected["$not"].get("$elemMatch", {})
                if any(all(item.get(field) == value for field, value in element_match.items()) for item in (actual or []) if isinstance(item, dict)):
                    return False
        elif actual != expected:
            return False
    return True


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
    def __init__(self, documents=()):
        self.documents = [copy.deepcopy(doc) for doc in documents]
        self.fail_update = False
        self.update_calls = 0

    async def find_one(self, query, projection=None, session=None):
        document = next((doc for doc in self.documents if matches(doc, query)), None)
        if document is None:
            return None
        if projection is not None:
            return {key: copy.deepcopy(document[key]) for key, enabled in projection.items() if enabled and key in document}
        return copy.deepcopy(document)

    async def insert_one(self, document, session=None):
        if any(doc.get("_id") == document.get("_id") for doc in self.documents):
            raise DuplicateKeyError("duplicate id")
        if "idempotency_key" in document and any(
            doc.get("developer_user_id") == document.get("developer_user_id")
            and doc.get("idempotency_key") == document.get("idempotency_key")
            for doc in self.documents
        ):
            raise DuplicateKeyError("duplicate request key")
        self.documents.append(copy.deepcopy(document))

    async def update_one(self, query, update, session=None):
        self.update_calls += 1
        if self.fail_update:
            raise RuntimeError("simulated target update failure")
        document = next((doc for doc in self.documents if matches(doc, query)), None)
        if not document:
            return SimpleNamespace(matched_count=0)
        document.update(copy.deepcopy(update.get("$set", {})))
        for field, amount in update.get("$inc", {}).items():
            document[field] = document.get(field, 0) + amount
        for field, value in update.get("$push", {}).items():
            document.setdefault(field, []).append(copy.deepcopy(value))
        return SimpleNamespace(matched_count=1)

    async def find_one_and_update(self, query, update, **_kwargs):
        self.update_calls += 1
        if self.fail_update:
            raise RuntimeError("simulated target update failure")
        document = next((doc for doc in self.documents if matches(doc, query)), None)
        if document is None:
            return None
        document.update(copy.deepcopy(update.get("$set", {})))
        for field, amount in update.get("$inc", {}).items():
            document[field] = document.get(field, 0) + amount
        for field, value in update.get("$addToSet", {}).items():
            document.setdefault(field, [])
            if value not in document[field]:
                document[field].append(copy.deepcopy(value))
        for field in update.get("$currentDate", {}):
            document[field] = datetime.now(timezone.utc)
        return copy.deepcopy(document)

    def find(self, query):
        return FakeCursor(doc for doc in self.documents if matches(doc, query))


class FakeSession:
    def __init__(self, database):
        self.database = database

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def with_transaction(self, callback):
        async with self.database.transaction_lock:
            snapshots = {
                name: copy.deepcopy(collection.documents)
                for name, collection in self.database.collections.items()
            }
            try:
                result = await callback(self)
            except Exception:
                for name, snapshot in snapshots.items():
                    self.database.collections[name].documents = snapshot
                raise
            if self.database.fail_after_commit:
                self.database.fail_after_commit = False
                raise RuntimeError("simulated lost commit acknowledgement")
            return result


class FakeClient:
    def __init__(self, database, supported=True):
        self.database = database
        self.supported = supported

    async def start_session(self):
        if not self.supported:
            raise RuntimeError("transactions unavailable")
        return FakeSession(self.database)


class FakeDatabase:
    def __init__(self, users=(), transactions_supported=True):
        users = [copy.deepcopy(user) for user in users]
        for user in users:
            key = subject_key(user["id"])
            user.setdefault("balance_history_revision", 0)
            user.setdefault("balance_history_subject_key", key)
        self.users = FakeCollection(users)
        self.user_stats = FakeCollection()
        self.adjustments = FakeCollection()
        self.transaction_lock = asyncio.Lock()
        self.fail_after_commit = False
        self.collections = {
            "users": self.users,
            "developer_cramcoin_adjustments": self.adjustments,
            "balance_history_meta": FakeCollection([{"_id": META_ID, "status": "active",
                "coverage_start": datetime(2020, 1, 1, tzinfo=timezone.utc)}]),
            "cramcoin_balance_baselines": FakeCollection([
                {"_id": subject_key(user["id"]), "user_id": user["id"],
                 "subject_key": subject_key(user["id"]), "balance": user.get("cramcoins", 0),
                 "revision": 0, "captured_at": datetime(2020, 1, 1, tzinfo=timezone.utc),
                 "is_active": user.get("is_active", True), "mongo_id": user.get("_id")}
                for user in users
            ]),
            "cramcoin_balance_events": FakeCollection(),
        }
        self.client = FakeClient(self, transactions_supported)

    def __getitem__(self, name):
        if name not in self.collections:
            self.collections[name] = FakeCollection()
        return self.collections[name]


class DeveloperCramcoinTests(unittest.TestCase):
    def setUp(self):
        self.developer_id = str(uuid4())
        self.target_id = str(uuid4())
        self.db = FakeDatabase([{
            "_id": str(uuid4()),
            "id": self.target_id,
            "is_active": True,
            "cramcoins": 500,
            "level": "Silver",
            "level_progression_points": 0,
            "level_baseline": "Silver",
            "level_baseline_points": 0,
            "total_questions": 12,
            "correct_answers": 8,
            "reward_claim_keys": ["existing-key"],
        }])
        self.service = DeveloperService(self.db)

    def request(self, operation="add", amount=100, reason="Approved local test adjustment", key=None):
        return CramcoinAdjustmentRequest(
            operation=operation,
            amount=amount,
            reason=reason,
            idempotency_key=key or str(uuid4()),
        )

    def call(self, request, target_id=None):
        return asyncio.run(self.service.adjust_cramcoins(
            self.developer_id, target_id or self.target_id, request
        ))

    def test_add_records_audit_and_preserves_level_without_touching_statistics(self):
        result = self.call(self.request("add", 700))
        user = self.db.users.documents[0]
        self.assertEqual((result["previous_balance"], result["new_balance"], result["actual_change"]), (500, 1200, 700))
        self.assertEqual(user["cramcoins"], 1200)
        self.assertEqual(user["level"], "Silver")
        self.assertEqual(user["level_progression_points"], 0)
        self.assertEqual(user["total_questions"], 12)
        self.assertEqual(user["correct_answers"], 8)
        self.assertEqual(user["reward_claim_keys"], ["existing-key"])
        self.assertEqual(len(self.db.adjustments.documents), 1)
        ledger = self.db.adjustments.documents[0]
        self.assertEqual(ledger["developer_user_id"], self.developer_id)
        self.assertEqual(ledger["target_user_id"], self.target_id)
        self.assertEqual(ledger["reason"], "Approved local test adjustment")
        self.assertEqual(ledger["source"], "developer_adjustment")
        event = self.db["cramcoin_balance_events"].documents[0]
        self.assertEqual((event["before_balance"], event["after_balance"], event["delta"]), (500, 1200, 700))
        self.assertEqual(event["event_type"], "developer_adjustment")

    def test_deduct_and_set_record_actual_changes(self):
        deducted = self.call(self.request("deduct", 150))
        self.assertEqual((deducted["previous_balance"], deducted["new_balance"], deducted["actual_change"]), (500, 350, -150))
        set_result = self.call(self.request("set", 800))
        self.assertEqual((set_result["previous_balance"], set_result["new_balance"], set_result["actual_change"]), (350, 800, 450))
        self.assertEqual(self.db.users.documents[0]["level"], "Silver")
        self.assertEqual(len(self.db.adjustments.documents), 2)
        self.assertEqual([event["delta"] for event in self.db["cramcoin_balance_events"].documents], [-150, 450])

    def test_deduct_cannot_make_balance_negative_and_writes_no_ledger(self):
        with self.assertRaises(HTTPException) as caught:
            self.call(self.request("deduct", 501))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 500)
        self.assertEqual(self.db.adjustments.documents, [])

    def test_missing_or_inactive_target_is_not_modified(self):
        with self.assertRaises(HTTPException) as missing:
            self.call(self.request(), str(uuid4()))
        self.assertEqual(missing.exception.status_code, 404)
        self.db.users.documents[0]["is_active"] = False
        with self.assertRaises(HTTPException) as inactive:
            self.call(self.request())
        self.assertEqual(inactive.exception.status_code, 404)
        self.assertEqual(self.db.adjustments.documents, [])

    def test_identical_retry_returns_original_record_without_double_adjustment(self):
        request = self.request("add", 75)
        first = self.call(request)
        second = self.call(request)
        self.assertEqual(first, second)
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 575)
        self.assertEqual(len(self.db.adjustments.documents), 1)

    def test_idempotency_key_reuse_with_different_payload_conflicts(self):
        key = str(uuid4())
        self.call(self.request("add", 75, key=key))
        with self.assertRaises(HTTPException) as caught:
            self.call(self.request("add", 80, key=key))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 575)
        self.assertEqual(len(self.db.adjustments.documents), 1)

    def test_concurrent_adjustments_do_not_overwrite_each_other(self):
        async def concurrently_adjust():
            return await asyncio.gather(
                self.service.adjust_cramcoins(self.developer_id, self.target_id, self.request("add", 20)),
                self.service.adjust_cramcoins(self.developer_id, self.target_id, self.request("add", 30)),
            )

        results = asyncio.run(concurrently_adjust())
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 550)
        self.assertEqual(len(self.db.adjustments.documents), 2)
        self.assertEqual({result["actual_change"] for result in results}, {20, 30})

    def test_concurrent_same_key_is_applied_once(self):
        request = self.request("add", 40)

        async def concurrently_retry():
            return await asyncio.gather(
                self.service.adjust_cramcoins(self.developer_id, self.target_id, request),
                self.service.adjust_cramcoins(self.developer_id, self.target_id, request),
            )

        results = asyncio.run(concurrently_retry())
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 540)
        self.assertEqual(len(self.db.adjustments.documents), 1)

    def test_transaction_failure_rolls_back_balance_and_ledger(self):
        self.db.users.fail_update = True
        with self.assertRaises(HTTPException) as caught:
            self.call(self.request("add", 60))
        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 500)
        self.assertEqual(self.db.adjustments.documents, [])

    def test_lost_commit_acknowledgement_reconciles_to_committed_result(self):
        self.db.fail_after_commit = True
        request = self.request("add", 60)
        result = self.call(request)
        self.assertEqual(result["new_balance"], 560)
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 560)
        self.assertEqual(len(self.db.adjustments.documents), 1)

    def test_unsupported_transactions_fail_closed_without_writes(self):
        self.db.client.supported = False
        with self.assertRaises(HTTPException) as caught:
            self.call(self.request("add", 60))
        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 500)
        self.assertEqual(self.db.adjustments.documents, [])

    def test_wallet_writes_fail_closed_until_history_baseline_is_active(self):
        self.db["balance_history_meta"].documents[0]["status"] = "initializing"
        with self.assertRaises(HTTPException):
            self.call(self.request("add", 60))
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 500)
        self.assertEqual(self.db.adjustments.documents, [])
        self.assertEqual(self.db["cramcoin_balance_events"].documents, [])

    def test_history_is_paginated_and_read_only(self):
        self.call(self.request("add", 10))
        self.call(self.request("add", 20))
        update_count = self.db.adjustments.update_calls
        history = asyncio.run(self.service.get_adjustment_history(self.target_id, limit=1, skip=0))
        self.assertEqual(history["limit"], 1)
        self.assertEqual(len(history["items"]), 1)
        self.assertEqual(self.db.adjustments.update_calls, update_count)

    def test_existing_achievement_reward_path_remains_separate(self):
        user_service = UserService(self.db)
        user_service.get_user_by_id = AsyncMock(return_value=SimpleNamespace(achievements=[]))

        async def unlock():
            return await user_service.unlock_achievement(self.target_id, "first_100")

        self.assertTrue(asyncio.run(unlock()))
        self.assertEqual(self.db.users.documents[0]["cramcoins"], 600)
        self.assertEqual(self.db.adjustments.documents, [])
        event = self.db["cramcoin_balance_events"].documents[0]
        self.assertEqual((event["before_balance"], event["after_balance"], event["delta"]), (500, 600, 100))
        self.assertEqual(event["event_type"], "achievement_reward")

    def test_request_validation_and_developer_auth_are_attached_to_both_endpoints(self):
        invalid_payloads = [
            {"operation": "other", "amount": 1, "reason": "meaningful test reason", "idempotency_key": str(uuid4())},
            {"operation": "add", "amount": 0, "reason": "meaningful test reason", "idempotency_key": str(uuid4())},
            {"operation": "deduct", "amount": -1, "reason": "meaningful test reason", "idempotency_key": str(uuid4())},
            {"operation": "set", "amount": True, "reason": "meaningful test reason", "idempotency_key": str(uuid4())},
            {"operation": "add", "amount": 1_000_000_001, "reason": "meaningful test reason", "idempotency_key": str(uuid4())},
            {"operation": "add", "amount": 1, "reason": "short", "idempotency_key": str(uuid4())},
            {"operation": "add", "amount": 1, "reason": "meaningful test reason", "idempotency_key": "bad-key"},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    CramcoinAdjustmentRequest.model_validate(payload)

        adjustment_routes = [
            route for route in developer_routes.router.routes
            if isinstance(route, APIRoute) and "cramcoin-adjustments" in route.path
        ]
        self.assertEqual(len(adjustment_routes), 2)
        for route in adjustment_routes:
            self.assertIn(require_developer, {dependency.call for dependency in route.dependant.dependencies})
        self.assertEqual({method for route in adjustment_routes for method in route.methods}, {"GET", "POST"})


if __name__ == "__main__":
    unittest.main()
