"""Isolated transactional account-deletion tests; no live database is used."""
import asyncio
import copy
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError

from models.developer import DeveloperAccountDeletionRequest
from routes import developer as developer_routes
from services.developer_account_deletion_service import DeveloperAccountDeletionService
from utils.auth import create_access_token, get_current_user_id
from utils.developer_auth import DEVELOPER_IDS_ENV, require_developer


def matches(document, query):
    for key, expected in query.items():
        actual = document.get(key)
        if isinstance(expected, dict):
            if "$ne" in expected and actual == expected["$ne"]:
                return False
            if "$regex" in expected:
                flags = re.IGNORECASE if "i" in expected.get("$options", "") else 0
                if not re.search(expected["$regex"], str(actual or ""), flags):
                    return False
        elif actual != expected:
            return False
    return True


class Cursor:
    def __init__(self, records):
        self.records = records

    async def to_list(self, length=None):
        return copy.deepcopy(self.records if length is None else self.records[:length])


class Collection:
    def __init__(self, records=()):
        self.records = copy.deepcopy(list(records))

    async def find_one(self, query, projection=None, **kwargs):
        record = next((item for item in self.records if matches(item, query)), None)
        return copy.deepcopy(record)

    async def count_documents(self, query, **kwargs):
        return sum(1 for item in self.records if matches(item, query))

    def find(self, query, **kwargs):
        return Cursor([item for item in self.records if matches(item, query)])

    async def insert_one(self, record, **kwargs):
        if any(item.get("_id") == record.get("_id") for item in self.records):
            raise RuntimeError("duplicate fake id")
        self.records.append(copy.deepcopy(record))

    async def delete_one(self, query, **kwargs):
        for index, item in enumerate(self.records):
            if matches(item, query):
                del self.records[index]
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)

    async def delete_many(self, query, **kwargs):
        before = len(self.records)
        self.records = [item for item in self.records if not matches(item, query)]
        return SimpleNamespace(deleted_count=before - len(self.records))

    async def update_many(self, query, update, **kwargs):
        matched = 0
        for item in self.records:
            filters = kwargs.get("array_filters") or []
            if filters:
                array_filter = filters[0]
                actor_id = array_filter.get("entitlement.developer_user_id")
                entitlements = item.get("chapter_entitlements", [])
                if actor_id and any(ent.get("developer_user_id") == actor_id for ent in entitlements if isinstance(ent, dict)):
                    for entitlement in entitlements:
                        if isinstance(entitlement, dict) and entitlement.get("developer_user_id") == actor_id:
                            entitlement["developer_user_id"] = update["$set"]["chapter_entitlements.$[entitlement].developer_user_id"]
                            entitlement["developer_user_deleted"] = update["$set"]["chapter_entitlements.$[entitlement].developer_user_deleted"]
                    matched += 1
                continue
            if matches(item, query):
                item.update(copy.deepcopy(update.get("$set", {})))
                matched += 1
        return SimpleNamespace(matched_count=matched)


class Session:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def with_transaction(self, callback):
        before = {name: copy.deepcopy(collection.records) for name, collection in self.db.collections.items()}
        committed = False
        try:
            result = await callback(self)
            if self.db.fail_before_commit:
                raise RuntimeError("transaction commit failed")
            committed = True
            if self.db.ambiguous_after_commit:
                self.db.ambiguous_after_commit = False
                raise RuntimeError("commit response was lost")
            return result
        except Exception:
            if not committed:
                for name in set(self.db.collections) - set(before):
                    del self.db.collections[name]
                for name, records in before.items():
                    self.db.collections[name].records = records
                self.db.fail_before_commit = False
            raise


class Client:
    def __init__(self, db):
        self.db = db

    async def start_session(self):
        if self.db.no_transactions:
            raise RuntimeError("transaction unsupported")
        return Session(self.db)


class FakeDatabase:
    def __init__(self, target_id, other_id, developer_id):
        self.users = Collection([
            {"_id": "target-doc", "id": target_id, "email": "target@example.com", "password_hash": "hash", "in_game_name": "Target", "is_active": True},
            {"_id": "other-doc", "id": other_id, "email": "other@example.invalid", "password_hash": "other-hash", "in_game_name": "Other", "is_active": True, "chapter_entitlements": [{"chapter_id": "chapter-1", "source": "developer_grant", "developer_user_id": target_id}]},
            {"_id": "developer-doc", "id": developer_id, "email": "dev@example.invalid", "password_hash": "dev-hash", "in_game_name": "Developer", "is_active": True},
        ])
        reward_key = f"quest:{target_id}:2026-12-13:quest-1"
        self.user_stats = Collection([{"_id": "stats-target", "user_id": target_id}, {"_id": "stats-other", "user_id": other_id}])
        self.daily_quests = Collection([{"_id": "daily-target", "user_id": target_id, "quests": []}, {"_id": "daily-other", "user_id": other_id}])
        self.quiz_attempts = Collection([{"_id": "attempt-target", "user_id": target_id}, {"_id": "attempt-other", "user_id": other_id}])
        self.quest_reward_ledger = Collection([{"_id": reward_key, "user_id": target_id, "kind": "quest", "amount": 50, "date": "2026-12-13"}])
        self.developer_cramcoin_adjustments = Collection([
            {"_id": "adjustment-target", "target_user_id": target_id, "actual_change": 10, "reason": "Test balance adjustment"},
            {"_id": "adjustment-other", "target_user_id": other_id, "actual_change": 5},
        ])
        self.developer_chapter_access_ledger = Collection([
            {"_id": "access-target", "target_user_id": target_id, "operation": "grant", "reason": "Test access grant"},
            {"_id": "access-other", "target_user_id": other_id, "operation": "grant"},
        ])
        self.developer_level_adjustments = Collection([
            {"_id": "level-target", "target_user_id": target_id, "developer_user_id": developer_id, "reason": "Test level adjustment"},
        ])
        self.developer_user_creation_audit = Collection([
            {"_id": "creation-target", "created_user_id": target_id, "developer_user_id": developer_id, "username": "Target", "email_verified": False},
        ])
        self.developer_content_audit = Collection([
            {"_id": "content-audit-current", "developer_user_id": developer_id},
            {"_id": "content-audit-former", "developer_user_id": target_id},
        ])
        self.question_versions = Collection([{"_id": "version-former", "question_id": "q1", "developer_user_id": target_id}])
        self.developer_account_deletions = Collection([{"_id": "prior-deletion", "developer_user_id": target_id, "idempotency_key": str(uuid4())}])
        self.subjects = Collection([{"_id": "subject", "id": "subject-1"}])
        self.pending_registrations = Collection([
            {"_id": "target@example.com", "registration_id": "target-registration",
             "status": "completed", "created_user_id": target_id},
            {"_id": "other@example.invalid", "registration_id": "other-registration",
             "status": "completed", "created_user_id": other_id},
            {"_id": "pending@example.invalid", "registration_id": "still-pending",
             "status": "pending"},
        ])
        self.profile_picture_cleanup = Collection()
        self.leaderboard_rewards = Collection()
        self.collections = {name: getattr(self, name) for name in (
            "users", "user_stats", "daily_quests", "quiz_attempts", "quest_reward_ledger",
            "developer_cramcoin_adjustments", "developer_chapter_access_ledger",
            "developer_level_adjustments", "developer_content_audit", "question_versions",
            "developer_user_creation_audit", "developer_account_deletions", "subjects",
            "pending_registrations", "profile_picture_cleanup", "leaderboard_rewards",
        )}
        self.client = Client(self)
        self.fail_before_commit = False
        self.ambiguous_after_commit = False
        self.no_transactions = False

    def __getitem__(self, name):
        if name not in self.collections:
            self.collections[name] = Collection()
        return self.collections[name]


class DeveloperAccountDeletionTests(unittest.TestCase):
    def setUp(self):
        self.developer_id = str(uuid4())
        self.target_id = str(uuid4())
        self.other_id = str(uuid4())
        self.db = FakeDatabase(self.target_id, self.other_id, self.developer_id)
        self.service = DeveloperAccountDeletionService(self.db)
        self.key = str(uuid4())
        self.request = DeveloperAccountDeletionRequest(reason="Remove requested test account", idempotency_key=self.key)
        self.allowlist = patch.dict(os.environ, {DEVELOPER_IDS_ENV: self.developer_id})
        self.allowlist.start()
        self.addCleanup(self.allowlist.stop)

    def run_async(self, coroutine):
        return asyncio.run(coroutine)

    def test_success_deletes_personal_records_and_anonymizes_retained_ledgers(self):
        response = self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
        self.assertEqual(response["outcome"], "deleted")
        self.assertNotEqual(response["deleted_user_ref"], self.target_id)
        self.assertNotIn(self.target_id, response["deleted_user_ref"])
        self.assertFalse(any(item["id"] == self.target_id for item in self.db.users.records))
        for collection_name in ("user_stats", "daily_quests", "quiz_attempts"):
            self.assertFalse(any(item.get("user_id") == self.target_id for item in self.db[collection_name].records))
        self.assertFalse(any(
            item.get("created_user_id") == self.target_id and item.get("status") == "completed"
            for item in self.db["pending_registrations"].records
        ))
        self.assertTrue(any(item.get("created_user_id") == self.other_id for item in self.db["pending_registrations"].records))
        self.assertTrue(any(item.get("status") == "pending" for item in self.db["pending_registrations"].records))
        self.assertEqual(len(self.db.quest_reward_ledger.records), 1)
        creation_audit = self.db.developer_user_creation_audit.records[0]
        self.assertNotEqual(creation_audit["created_user_id"], self.target_id)
        self.assertEqual(creation_audit["username"], "Deleted user")
        quest_record = self.db.quest_reward_ledger.records[0]
        self.assertTrue(quest_record["account_deleted"])
        self.assertEqual(quest_record["user_id"], response["deleted_user_ref"])
        self.assertEqual(quest_record["amount"], 50)
        self.assertNotIn(self.target_id, quest_record["_id"])
        self.assertEqual(self.db.developer_cramcoin_adjustments.records[0]["actual_change"], 10)
        self.assertEqual(self.db.developer_cramcoin_adjustments.records[0]["target_user_id"], response["deleted_user_ref"])
        self.assertEqual(self.db.developer_chapter_access_ledger.records[0]["target_user_id"], response["deleted_user_ref"])
        self.assertTrue(all(item.get("developer_user_id") != self.target_id for item in self.db.developer_cramcoin_adjustments.records))
        self.assertTrue(all(item.get("developer_user_id") != self.target_id for item in self.db.developer_chapter_access_ledger.records))
        self.assertTrue(all(item.get("developer_user_id") != self.target_id for item in self.db.developer_content_audit.records))
        self.assertEqual(self.db.question_versions.records[0]["developer_user_id"], response["deleted_user_ref"])
        self.assertEqual(self.db.developer_account_deletions.records[0]["developer_user_id"], response["deleted_user_ref"])
        retained_entitlement = self.db.users.records[0]["chapter_entitlements"][0]
        self.assertEqual(retained_entitlement["developer_user_id"], response["deleted_user_ref"])
        self.assertTrue(retained_entitlement["developer_user_deleted"])
        self.assertTrue(any(item["id"] == self.other_id for item in self.db.users.records))
        self.assertTrue(any(item.get("user_id") == self.other_id for item in self.db.quiz_attempts.records))
        self.assertEqual(self.db.subjects.records, [{"_id": "subject", "id": "subject-1"}])
        audit = next(item for item in self.db["developer_account_deletions"].records if item.get("idempotency_key") == self.key)
        self.assertEqual(audit["reason"], self.request.reason)
        self.assertNotIn(self.target_id, str(audit))

    def test_deleted_account_email_can_begin_a_fresh_registration(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from models.user import UserCreate
        from services.registration_service import RegistrationService
        from tests.test_registration_otp import FakeCollection

        self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
        pending = FakeCollection(self.db.pending_registrations.records)
        limits = FakeCollection()

        class RegistrationDb:
            def __init__(inner, users, user_stats):
                inner.users = users
                inner.user_stats = user_stats

            def __getitem__(inner, name):
                if name == "pending_registrations":
                    return pending
                if name == "registration_email_limits":
                    return limits
                raise KeyError(name)

        email = SimpleNamespace(
            ensure_configured=lambda: None,
            send_registration_otp=AsyncMock(),
        )
        with patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"}):
            registration = RegistrationService(RegistrationDb(self.db.users, self.db.user_stats), email)
            response = self.run_async(registration.initiate(UserCreate(
                email="target@example.com", in_game_name="TargetAgain", password="safe-test-password"
            )))

        self.assertEqual(len(pending.docs), 3, pending.docs)
        email.send_registration_otp.assert_awaited_once()
        self.assertEqual(email.send_registration_otp.await_args.args[0], "target@example.com")
        created_registration = next(item for item in pending.docs if item.get("_id") == "target@example.com")
        self.assertEqual(created_registration["status"], "pending")
        self.assertEqual(response["registration_id"], created_registration["registration_id"])
        self.assertFalse(any(item.get("id") == self.target_id for item in self.db.users.records))

    def test_same_idempotency_request_replays_and_new_key_is_not_found(self):
        first = self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
        replay = self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
        self.assertEqual(first, replay)
        matching = [item for item in self.db["developer_account_deletions"].records if item.get("idempotency_key") == self.key]
        self.assertEqual(len(matching), 1)
        different_payload = DeveloperAccountDeletionRequest(reason="A different deletion reason", idempotency_key=self.key)
        with self.assertRaises(HTTPException) as conflict:
            self.run_async(self.service.delete_user(self.developer_id, self.target_id, different_payload))
        self.assertEqual(conflict.exception.status_code, 409)
        new_key = DeveloperAccountDeletionRequest(reason=self.request.reason, idempotency_key=str(uuid4()))
        with self.assertRaises(HTTPException) as missing:
            self.run_async(self.service.delete_user(self.developer_id, self.target_id, new_key))
        self.assertEqual(missing.exception.status_code, 404)

    def test_invalid_id_missing_account_and_invalid_request_are_rejected(self):
        with self.assertRaises(HTTPException) as invalid_id:
            self.run_async(self.service.delete_user(self.developer_id, "not-a-uuid", self.request))
        self.assertEqual(invalid_id.exception.status_code, 422)
        with self.assertRaises(HTTPException) as missing:
            self.run_async(self.service.delete_user(self.developer_id, str(uuid4()), self.request))
        self.assertEqual(missing.exception.status_code, 404)
        with self.assertRaises(ValidationError):
            DeveloperAccountDeletionRequest(reason="   ", idempotency_key="not-a-uuid")
        with self.assertRaises(ValidationError):
            DeveloperAccountDeletionRequest(reason="short", idempotency_key=self.key, unexpected="field")

    def test_self_deletion_and_allowlisted_developer_accounts_are_protected(self):
        for protected_id in (self.developer_id, str(uuid4())):
            if protected_id != self.developer_id:
                with patch.dict(os.environ, {DEVELOPER_IDS_ENV: f"{self.developer_id},{protected_id}"}):
                    with self.assertRaises(HTTPException) as denied:
                        self.run_async(self.service.delete_user(self.developer_id, protected_id, self.request))
            else:
                with self.assertRaises(HTTPException) as denied:
                    self.run_async(self.service.delete_user(self.developer_id, protected_id, self.request))
            self.assertEqual(denied.exception.status_code, 409)
        self.assertEqual(len(self.db.users.records), 3)

    def test_transaction_failure_rolls_back_all_changes(self):
        self.db.fail_before_commit = True
        before = {name: copy.deepcopy(collection.records) for name, collection in self.db.collections.items()}
        with self.assertRaises(HTTPException) as failed:
            self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
        self.assertEqual(failed.exception.status_code, 503)
        self.assertEqual({name: collection.records for name, collection in self.db.collections.items()}, before)

    def test_profile_picture_cleanup_is_enqueued_in_deletion_transaction(self):
        filename = "d" * 32 + ".png"
        image_url = f"/api/uploads/profile-pictures/{filename}"
        self.db.users.records[0]["profile_picture_url"] = image_url
        with patch("services.developer_account_deletion_service.drain_profile_picture_cleanup_queue", new=AsyncMock()):
            self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
        jobs = self.db.profile_picture_cleanup.records
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["image_url"], image_url)
        self.assertEqual(jobs[0]["deletion_ref"], next(
            row["deleted_user_ref"] for row in self.db.developer_account_deletions.records
            if row.get("idempotency_key") == self.key
        ))

    def test_failed_transaction_does_not_commit_profile_cleanup_job(self):
        self.db.users.records[0]["profile_picture_url"] = f"/api/uploads/profile-pictures/{'e' * 32}.jpg"
        before = copy.deepcopy(self.db.profile_picture_cleanup.records)
        self.db.fail_before_commit = True
        with self.assertRaises(HTTPException):
            self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
        self.assertEqual(self.db.profile_picture_cleanup.records, before)

    def test_shared_profile_picture_is_retained(self):
        filename = "f" * 32 + ".webp"
        image_url = f"/api/uploads/profile-pictures/{filename}"
        self.db.users.records[0]["profile_picture_url"] = image_url
        self.db.users.records[1]["profile_picture_url"] = image_url
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / filename
            image_path.write_bytes(b"shared image")
            with patch("services.profile_picture_service.profile_picture_directory", return_value=Path(directory)):
                self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
            self.assertTrue(image_path.exists())
            self.assertEqual(self.db.profile_picture_cleanup.records, [])

    def test_unreferenced_picture_is_removed_after_commit(self):
        filename = "a" * 32 + ".jpg"
        image_url = f"/api/uploads/profile-pictures/{filename}"
        self.db.users.records[0]["profile_picture_url"] = image_url
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / filename
            image_path.write_bytes(b"test image")
            with patch("services.profile_picture_service.profile_picture_directory", return_value=Path(directory)):
                self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
            self.assertFalse(image_path.exists())
            self.assertEqual(self.db.profile_picture_cleanup.records, [])

    def test_failed_picture_cleanup_remains_retryable(self):
        from services.profile_picture_service import drain_profile_picture_cleanup_queue
        filename = "b" * 32 + ".png"
        image_url = f"/api/uploads/profile-pictures/{filename}"
        self.db.users.records[0]["profile_picture_url"] = image_url
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / filename
            image_path.write_bytes(b"test image")
            with patch("services.profile_picture_service.profile_picture_directory", return_value=Path(directory)), \
                 patch.object(Path, "unlink", side_effect=OSError("test failure")):
                self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
            self.assertTrue(image_path.exists())
            self.assertEqual(len(self.db.profile_picture_cleanup.records), 1)
            with patch("services.profile_picture_service.profile_picture_directory", return_value=Path(directory)):
                self.run_async(drain_profile_picture_cleanup_queue(self.db))
            self.assertFalse(image_path.exists())
            self.assertEqual(self.db.profile_picture_cleanup.records, [])

    def test_ambiguous_commit_is_reconciled_without_repeating_deletion(self):
        self.db.ambiguous_after_commit = True
        response = self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
        self.assertEqual(response["outcome"], "deleted")
        matching = [item for item in self.db["developer_account_deletions"].records if item.get("idempotency_key") == self.key]
        self.assertEqual(len(matching), 1)
        self.assertFalse(any(item["id"] == self.target_id for item in self.db.users.records))

    def test_missing_transaction_support_fails_closed(self):
        self.db.no_transactions = True
        with self.assertRaises(HTTPException) as failed:
            self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
        self.assertEqual(failed.exception.status_code, 503)
        self.assertTrue(any(item["id"] == self.target_id for item in self.db.users.records))

    def test_duplicate_internal_user_ids_fail_closed(self):
        self.db.users.records.append(copy.deepcopy(self.db.users.records[0]))
        before = copy.deepcopy(self.db.users.records)
        with self.assertRaises(HTTPException) as failed:
            self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
        self.assertEqual(failed.exception.status_code, 503)
        self.assertEqual(self.db.users.records, before)

    def test_deleted_user_cannot_reuse_an_existing_bearer_token(self):
        self.run_async(self.service.delete_user(self.developer_id, self.target_id, self.request))
        users = self.db.users
        with patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"}):
            token = create_access_token({"sub": self.target_id})
            with patch("database.db.get_database", new=AsyncMock(return_value=SimpleNamespace(users=users))):
                with self.assertRaises(HTTPException) as denied:
                    self.run_async(get_current_user_id(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)))
        self.assertEqual(denied.exception.status_code, 401)

    def test_delete_route_is_developer_protected_and_has_single_account_path(self):
        route = next(item for item in developer_routes.router.routes if isinstance(item, APIRoute) and item.path == "/users/{user_id}" and "DELETE" in item.methods)
        self.assertIn(require_developer, {dependency.call for dependency in route.dependant.dependencies})
        self.assertEqual(route.path, "/users/{user_id}")


if __name__ == "__main__":
    unittest.main()
