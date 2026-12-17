"""Isolated tests for transactional developer level assignments."""
import asyncio
import copy
import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.routing import APIRoute
from pydantic import ValidationError

from models.developer import DeveloperLevelAdjustmentRequest
from routes import developer as developer_routes
from services.developer_level_service import DeveloperLevelService
from services.user_service import UserService
from utils.developer_auth import DEVELOPER_IDS_ENV, require_developer
from utils.progression import LEVELS, progression_award_state
from tests.test_leaderboard_rewards import FakeDb as BalanceHistoryFakeDb
from services.balance_history_service import subject_key


def matches(document, query):
    for key, expected in query.items():
        actual = document.get(key)
        if isinstance(expected, dict):
            if "$exists" in expected and ((key in document) != expected["$exists"]):
                return False
        elif actual != expected:
            return False
    return True


class Collection:
    def __init__(self, rows=()):
        self.rows = copy.deepcopy(list(rows))

    async def find_one(self, query, **_kwargs):
        return copy.deepcopy(next((row for row in self.rows if matches(row, query)), None))

    async def insert_one(self, row, **_kwargs):
        if any(item.get("_id") == row.get("_id") for item in self.rows):
            raise RuntimeError("duplicate fake id")
        if any(item.get("developer_user_id") == row.get("developer_user_id") and item.get("idempotency_key") == row.get("idempotency_key") for item in self.rows):
            raise RuntimeError("duplicate fake request key")
        self.rows.append(copy.deepcopy(row))

    async def update_one(self, query, update, **_kwargs):
        row = next((item for item in self.rows if matches(item, query)), None)
        if row is None:
            return SimpleNamespace(matched_count=0)
        row.update(copy.deepcopy(update.get("$set", {})))
        for key, amount in update.get("$inc", {}).items():
            row[key] = row.get(key, 0) + amount
        return SimpleNamespace(matched_count=1)


class Session:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def with_transaction(self, callback):
        before = {name: copy.deepcopy(collection.rows) for name, collection in self.db.collections.items()}
        committed = False
        result = await callback(self)
        if self.db.fail_before_commit:
            for name, rows in before.items():
                self.db.collections[name].rows = rows
            raise RuntimeError("transaction failed")
        committed = True
        if self.db.ambiguous_after_commit and committed:
            self.db.ambiguous_after_commit = False
            raise RuntimeError("commit acknowledgement lost")
        return result


class Client:
    def __init__(self, db):
        self.db = db

    async def start_session(self):
        if not self.db.transactions_supported:
            raise RuntimeError("transactions unavailable")
        return Session(self.db)


class FakeDatabase:
    def __init__(self, user):
        self.users = Collection([user])
        self.developer_level_adjustments = Collection()
        self.collections = {"users": self.users, "developer_level_adjustments": self.developer_level_adjustments}
        self.client = Client(self)
        self.transactions_supported = True
        self.fail_before_commit = False
        self.ambiguous_after_commit = False

    def __getitem__(self, name):
        return self.collections[name]


class DeveloperLevelTests(unittest.TestCase):
    def setUp(self):
        self.developer_id = str(uuid4())
        self.target_id = str(uuid4())
        self.db = FakeDatabase({
            "_id": "user-doc", "id": self.target_id, "is_active": True,
            "cramcoins": 77, "level": "Gold", "level_progression_points": 7_000,
            "level_baseline": "Novice", "level_baseline_points": 0,
            "total_questions": 23, "achievements": [],
        })
        self.service = DeveloperLevelService(self.db)
        self.allowlist = patch.dict(os.environ, {DEVELOPER_IDS_ENV: self.developer_id})
        self.allowlist.start()
        self.addCleanup(self.allowlist.stop)

    def request(self, level="Silver", reason="Reviewed progression correction", key=None):
        return DeveloperLevelAdjustmentRequest(
            target_level=level, reason=reason, idempotency_key=key or str(uuid4())
        )

    def call(self, request, target=None):
        return asyncio.run(self.service.adjust_level(self.developer_id, target or self.target_id, request))

    def test_every_valid_level_can_be_assigned_and_records_baseline(self):
        for level in LEVELS:
            result = self.call(self.request(level=level))
            self.assertEqual(result["new_level"], level)
            self.assertEqual(self.db.users.rows[0]["level"], level)
            self.assertEqual(self.db.users.rows[0]["level_baseline"], level)
            self.assertEqual(self.db.users.rows[0]["level_baseline_points"], 7_000)
        self.assertEqual(self.db.users.rows[0]["cramcoins"], 77)
        self.assertEqual(self.db.users.rows[0]["total_questions"], 23)

    def test_manual_lowering_and_raising_preserve_points_and_set_new_progression_baseline(self):
        lower = self.call(self.request("Bronze"))
        self.assertEqual(lower["previous_level"], "Gold")
        user = self.db.users.rows[0]
        self.assertEqual((user["level"], user["level_progression_points"], user["cramcoins"]), ("Bronze", 7_000, 77))
        self.assertEqual(progression_award_state(user, 1_499)["level"], "Bronze")
        self.assertEqual(progression_award_state(user, 1_500)["level"], "Silver")
        raised = self.call(self.request("Platinum"))
        self.assertEqual(raised["previous_level"], "Bronze")
        self.assertEqual(self.db.users.rows[0]["level"], "Platinum")
        self.assertEqual(self.db.users.rows[0]["level_progression_points"], 7_000)

    def test_progression_thresholds_advance_from_persisted_level_baseline(self):
        user = {
            "level": "Silver", "level_baseline": "Silver",
            "level_progression_points": 4_000, "level_baseline_points": 4_000,
            "cramcoins": 0,
        }
        self.assertEqual(progression_award_state(user, 2_499)["level"], "Silver")
        earned = progression_award_state(user, 2_500)
        self.assertEqual(earned["level"], "Gold")
        self.assertEqual(earned["level_progression_points"], 6_500)
        # A wallet spend changes no progression input, so the earned rank holds.
        user.update(earned)
        user["cramcoins"] = 0
        self.assertEqual(progression_award_state(user, 0)["level"], "Gold")

    def test_quiz_reward_advances_persistent_level_and_wallet_spending_does_not_lower_it(self):
        user = self.db.users.rows[0]
        user.update({
            "level": "Bronze", "level_baseline": "Bronze",
            "level_progression_points": 0, "level_baseline_points": 0,
            "cramcoins": 0, "total_questions": 0, "correct_answers": 0,
            "total_time": 0, "streak": 0, "best_streak": 0,
        })
        history_db = BalanceHistoryFakeDb()
        key = subject_key(self.target_id)
        user.update({"_id": "mongo-target", "balance_history_revision": 0,
                     "balance_history_subject_key": key})
        history_db.users.rows[0] = user
        history_db["cramcoin_balance_baselines"].rows = [{
            "_id": key, "user_id": self.target_id, "subject_key": key, "balance": 0,
            "revision": 0, "captured_at": datetime(2020, 1, 1, tzinfo=timezone.utc),
            "is_active": True, "mongo_id": "mongo-target",
        }]
        service = UserService(history_db)
        asyncio.run(service.update_user_stats(self.target_id, 1, 1, 30, 1_500))
        self.assertEqual(user["level"], "Silver")
        self.assertEqual(user["level_progression_points"], 1_500)
        event = history_db["cramcoin_balance_events"].rows[0]
        self.assertEqual((event["before_balance"], event["after_balance"], event["delta"]), (0, 1_500, 1_500))
        self.assertEqual(event["event_type"], "quiz_reward")

        user["cramcoins"] -= 1_500  # Mirrors a wallet-only purchase/deduction.
        self.assertEqual(user["level"], "Silver")
        asyncio.run(service.update_user_stats(self.target_id, 1, 1, 30, 0))
        self.assertEqual(user["level"], "Silver")

    def test_duplicate_request_replays_and_conflicting_payload_rejects(self):
        key = str(uuid4())
        request = self.request("Silver", key=key)
        first = self.call(request)
        self.assertEqual(self.call(request), first)
        self.assertEqual(len(self.db.developer_level_adjustments.rows), 1)
        with self.assertRaises(HTTPException) as conflict:
            self.call(self.request("Gold", key=key))
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertEqual(len(self.db.developer_level_adjustments.rows), 1)

    def test_missing_user_and_developer_accounts_are_protected(self):
        with self.assertRaises(HTTPException) as missing:
            self.call(self.request(), str(uuid4()))
        self.assertEqual(missing.exception.status_code, 404)
        with patch.dict(os.environ, {DEVELOPER_IDS_ENV: f"{self.developer_id},{self.target_id}"}):
            with self.assertRaises(HTTPException) as protected:
                self.call(self.request())
        self.assertEqual(protected.exception.status_code, 409)

    def test_request_validation_and_developer_route_guard(self):
        for payload in (
            {"target_level": "Mythic", "reason": "Reviewed progression correction", "idempotency_key": str(uuid4())},
            {"target_level": "Silver", "reason": "short", "idempotency_key": str(uuid4())},
            {"target_level": "Silver", "reason": "Reviewed progression correction", "idempotency_key": "bad"},
            {"target_level": "Silver", "reason": "Reviewed progression correction", "idempotency_key": str(uuid4()), "level": "Diamond"},
        ):
            with self.assertRaises(ValidationError):
                DeveloperLevelAdjustmentRequest.model_validate(payload)
        route = next(item for item in developer_routes.router.routes if isinstance(item, APIRoute) and item.path == "/users/{user_id}/level-adjustments")
        self.assertEqual(route.methods, {"POST"})
        self.assertIn(require_developer, {dependency.call for dependency in route.dependant.dependencies})

    def test_transaction_rollback_unavailable_and_ambiguous_commit(self):
        original = copy.deepcopy(self.db.users.rows)
        self.db.fail_before_commit = True
        with self.assertRaises(HTTPException) as rollback:
            self.call(self.request())
        self.assertEqual(rollback.exception.status_code, 503)
        self.assertEqual(self.db.users.rows, original)
        self.db.fail_before_commit = False
        self.db.transactions_supported = False
        with self.assertRaises(HTTPException) as unavailable:
            self.call(self.request())
        self.assertEqual(unavailable.exception.status_code, 503)
        self.assertEqual(self.db.users.rows, original)
        self.db.transactions_supported = True
        self.db.ambiguous_after_commit = True
        request = self.request("Silver")
        result = self.call(request)
        self.assertEqual(result["new_level"], "Silver")
        self.assertEqual(self.db.users.rows[0]["level"], "Silver")
        self.assertEqual(len(self.db.developer_level_adjustments.rows), 1)

    def test_current_level_assignment_is_audited_without_resetting_baseline(self):
        request = self.request("Gold")
        result = self.call(request)
        self.assertEqual(result["outcome"], "no_change")
        self.assertEqual(self.db.users.rows[0]["level_baseline"], "Novice")
        self.assertEqual(len(self.db.developer_level_adjustments.rows), 1)


if __name__ == "__main__":
    unittest.main()
