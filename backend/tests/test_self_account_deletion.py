"""Isolated tests for authenticated self-deletion; no live database is used."""
import asyncio
import copy
import os
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from datetime import timedelta

from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError

from models.user import SelfAccountDeletionRequest
from services.self_account_deletion_service import SelfAccountDeletionService
from tests.test_developer_account_deletion import FakeDatabase
from routes import auth as auth_routes
from utils.auth import create_access_token, get_current_user_id, get_deletion_subject
from utils.developer_auth import DEVELOPER_IDS_ENV


class SelfAccountDeletionTests(unittest.TestCase):
    def setUp(self):
        self.developer_id = str(uuid4())
        self.target_id = str(uuid4())
        self.other_id = str(uuid4())
        self.db = FakeDatabase(self.target_id, self.other_id, self.developer_id)
        self.db["profile_picture_cleanup"]
        self.service = SelfAccountDeletionService(self.db)
        self.key = str(uuid4())
        self.request = SelfAccountDeletionRequest(
            password="test-password",
            confirmation="DELETE MY ACCOUNT",
            idempotency_key=self.key,
        )
        self.allowlist = patch.dict(os.environ, {DEVELOPER_IDS_ENV: self.developer_id})
        self.allowlist.start()
        self.addCleanup(self.allowlist.stop)

    @staticmethod
    def run_async(coro):
        return asyncio.run(coro)

    def _delete(self, request=None):
        with patch("services.self_account_deletion_service.verify_password", return_value=True):
            return self.run_async(self.service.delete_current_user(self.target_id, request or self.request))

    def test_self_deletion_removes_account_and_personal_data_and_preserves_other_users(self):
        result = self._delete()
        self.assertEqual(result["outcome"], "deleted")
        self.assertFalse(any(row.get("id") == self.target_id for row in self.db.users.records))
        self.assertTrue(any(row.get("id") == self.other_id for row in self.db.users.records))
        for name in ("user_stats", "daily_quests", "quiz_attempts"):
            self.assertFalse(any(row.get("user_id") == self.target_id for row in self.db[name].records))
        self.assertTrue(any(row.get("user_id") == self.other_id for row in self.db.quiz_attempts.records))
        self.assertFalse(any(
            row.get("created_user_id") == self.target_id and row.get("status") == "completed"
            for row in self.db.pending_registrations.records
        ))
        self.assertTrue(any(row.get("status") == "pending" for row in self.db.pending_registrations.records))
        reward = self.db.quest_reward_ledger.records[0]
        self.assertTrue(reward["account_deleted"])
        self.assertNotEqual(reward["user_id"], self.target_id)
        audit = self.db["self_account_deletions"].records[0]
        self.assertEqual(audit["operation"], "self_account_deleted")
        self.assertEqual(audit["idempotency_key"], self.key)
        self.assertNotIn(self.target_id, str(audit))
        self.assertNotIn("target@example.com", str(audit))
        self.assertEqual(audit["reason"], "Self-service account deletion requested after password reauthentication.")
        self.assertEqual(self.db.developer_cramcoin_adjustments.records[0]["target_user_id"], audit["target_user_ref"])
        self.assertEqual(self.db.developer_cramcoin_adjustments.records[1]["target_user_id"], self.other_id)

    def test_password_reauthentication_is_required(self):
        with patch("services.self_account_deletion_service.verify_password", return_value=False):
            with self.assertRaises(HTTPException) as error:
                self.run_async(self.service.delete_current_user(self.target_id, self.request))
        self.assertEqual(error.exception.status_code, 403)
        self.assertTrue(any(row.get("id") == self.target_id for row in self.db.users.records))
        self.assertEqual(self.db["self_account_deletions"].records, [])

    def test_allowlisted_developer_is_protected_and_missing_allowlist_fails_closed(self):
        with self.assertRaises(HTTPException) as protected:
            self.run_async(self.service.delete_current_user(self.developer_id, self.request))
        self.assertEqual(protected.exception.status_code, 409)
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(HTTPException) as unavailable:
                self.run_async(self.service.delete_current_user(self.target_id, self.request))
        self.assertEqual(unavailable.exception.status_code, 503)
        self.assertTrue(any(row.get("id") == self.target_id for row in self.db.users.records))

    def test_transaction_failure_rolls_back_user_ledgers_and_personal_data(self):
        self.db.users.records[0]["profile_picture_url"] = f"/api/uploads/profile-pictures/{'d' * 32}.png"
        before = {name: copy.deepcopy(items.records) for name, items in self.db.collections.items()}
        self.db.fail_before_commit = True
        with self.assertRaises(HTTPException) as error:
            self._delete()
        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual({name: items.records for name, items in self.db.collections.items()}, before)

    def test_ambiguous_commit_is_reconciled_from_immutable_audit_record(self):
        self.db.ambiguous_after_commit = True
        result = self._delete()
        self.assertEqual(result["outcome"], "deleted")
        self.assertEqual(len(self.db["self_account_deletions"].records), 1)
        self.assertFalse(any(row.get("id") == self.target_id for row in self.db.users.records))

    def test_missing_transaction_support_fails_closed(self):
        self.db.no_transactions = True
        with self.assertRaises(HTTPException) as error:
            self._delete()
        self.assertEqual(error.exception.status_code, 503)
        self.assertTrue(any(row.get("id") == self.target_id for row in self.db.users.records))

    def test_duplicate_request_replays_same_result_without_repeating_deletion(self):
        first = self._delete()
        replay = self._delete()
        self.assertEqual(first, replay)
        self.assertEqual(len(self.db["self_account_deletions"].records), 1)

    def test_profile_picture_is_queued_and_deleted_after_commit(self):
        filename = "a" * 32 + ".png"
        image_url = f"/api/uploads/profile-pictures/{filename}"
        self.db.users.records[0]["profile_picture_url"] = image_url
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / filename
            image_path.write_bytes(b"test image")
            with patch("services.profile_picture_service.profile_picture_directory", return_value=Path(directory)), \
                 patch("services.self_account_deletion_service.verify_password", return_value=True):
                self.run_async(self.service.delete_current_user(self.target_id, self.request))
            self.assertFalse(image_path.exists())
            self.assertEqual(self.db["profile_picture_cleanup"].records, [])

    def test_shared_picture_is_not_deleted_for_another_account(self):
        filename = "b" * 32 + ".webp"
        image_url = f"/api/uploads/profile-pictures/{filename}"
        self.db.users.records[0]["profile_picture_url"] = image_url
        self.db.users.records[1]["profile_picture_url"] = image_url
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / filename
            image_path.write_bytes(b"shared test image")
            with patch("services.profile_picture_service.profile_picture_directory", return_value=Path(directory)), \
                 patch("services.self_account_deletion_service.verify_password", return_value=True):
                self.run_async(self.service.delete_current_user(self.target_id, self.request))
            self.assertTrue(image_path.exists())
            self.assertTrue(any(row.get("id") == self.other_id for row in self.db.users.records))
            self.assertEqual(self.db["profile_picture_cleanup"].records, [])

    def test_cleanup_failure_is_durable_and_retryable(self):
        from services import profile_picture_service
        filename = "c" * 32 + ".jpg"
        image_url = f"/api/uploads/profile-pictures/{filename}"
        self.db.users.records[0]["profile_picture_url"] = image_url
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / filename
            image_path.write_bytes(b"test image")
            with patch("services.profile_picture_service.profile_picture_directory", return_value=Path(directory)), \
                 patch("services.self_account_deletion_service.verify_password", return_value=True), \
                 patch.object(Path, "unlink", side_effect=OSError("test failure")):
                result = self.run_async(self.service.delete_current_user(self.target_id, self.request))
            self.assertEqual(result["outcome"], "deleted")
            self.assertEqual(len(self.db["profile_picture_cleanup"].records), 1)
            with patch("services.profile_picture_service.profile_picture_directory", return_value=Path(directory)):
                self.run_async(profile_picture_service.drain_profile_picture_cleanup_queue(self.db))
            self.assertFalse(image_path.exists())
            self.assertEqual(self.db["profile_picture_cleanup"].records, [])

    def test_http_endpoint_requires_auth_and_has_no_client_target_id(self):
        route = next(
            item for item in auth_routes.router.routes
            if isinstance(item, APIRoute) and item.path == "/me" and "DELETE" in item.methods
        )
        self.assertIn(get_deletion_subject, {dep.call for dep in route.dependant.dependencies})
        self.assertFalse(route.dependant.path_params)
        with self.assertRaises(ValidationError):
            SelfAccountDeletionRequest(
                password="test-password", confirmation="DELETE MY ACCOUNT",
                idempotency_key=self.key, user_id=self.other_id,
            )

    def test_lost_response_retry_uses_valid_jwt_without_live_user_record(self):
        with patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"}):
            token = create_access_token({"sub": self.target_id})
            first = self._delete()
            # Model a lost HTTP response: the committed service result is
            # discarded, while the original bearer token/key are retried.
            credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
            subject = self.run_async(get_deletion_subject(credentials))
            self.assertEqual(subject, self.target_id)
            replay = self._delete()
        self.assertEqual(first, replay)
        self.assertFalse(any(row.get("id") == self.target_id for row in self.db.users.records))
        self.assertEqual(len(self.db["self_account_deletions"].records), 1)

    def test_other_subject_cannot_replay_deleted_subject_receipt(self):
        other_subject = str(uuid4())
        with patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"}):
            token = create_access_token({"sub": other_subject})
            subject = self.run_async(get_deletion_subject(
                HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
            ))
        self._delete()
        self.assertNotEqual(
            self.service._scoped_key(subject, self.key),
            self.service._scoped_key(self.target_id, self.key),
        )
        # This subject has no matching account in this isolated fixture; the
        # receipt is not disclosed and no original response is replayed.
        with patch("services.self_account_deletion_service.verify_password", return_value=True):
            with self.assertRaises(HTTPException) as denied:
                self.run_async(self.service.delete_current_user(subject, self.request))
        self.assertEqual(denied.exception.status_code, 404)

    def test_same_subject_key_with_different_request_fingerprint_is_rejected(self):
        self._delete()
        changed = type("Request", (), {
            "idempotency_key": self.key,
            "confirmation": "DELETE MY ACCOUNT ",
            "password": self.request.password,
        })()
        with self.assertRaises(HTTPException) as conflict:
            self.run_async(self.service.delete_current_user(self.target_id, changed))
        self.assertEqual(conflict.exception.status_code, 409)

    def test_unknown_key_still_requires_current_password_for_existing_account(self):
        from types import SimpleNamespace
        request = SimpleNamespace(
            idempotency_key=str(uuid4()),
            confirmation="DELETE MY ACCOUNT",
            password=self.request.password,
        )
        with patch("services.self_account_deletion_service.verify_password", return_value=False):
            with self.assertRaises(HTTPException) as denied:
                self.run_async(self.service.delete_current_user(self.target_id, request))
        self.assertEqual(denied.exception.status_code, 403)
        self.assertTrue(any(row.get("id") == self.target_id for row in self.db.users.records))

    def test_expired_and_invalid_jwts_are_rejected_for_deletion(self):
        with patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"}):
            expired = create_access_token({"sub": self.target_id}, timedelta(seconds=-1))
            malformed = "not.a.valid.jwt"
            for token in (expired, malformed):
                with self.assertRaises(HTTPException) as denied:
                    self.run_async(get_deletion_subject(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)))
                self.assertEqual(denied.exception.status_code, 401)

    def test_other_auth_routes_still_require_existing_account(self):
        route = next(item for item in auth_routes.router.routes if isinstance(item, APIRoute) and item.path == "/me" and "GET" in item.methods)
        self.assertIn(get_current_user_id, {dep.call for dep in route.dependant.dependencies})
        self.assertNotIn(get_deletion_subject, {dep.call for dep in route.dependant.dependencies})

    def test_request_requires_exact_confirmation_and_uuid_key(self):
        with self.assertRaises(ValidationError):
            SelfAccountDeletionRequest(password="x", confirmation="yes", idempotency_key=self.key)
        with self.assertRaises(ValidationError):
            SelfAccountDeletionRequest(password="x", confirmation="DELETE MY ACCOUNT", idempotency_key="bad")
        with self.assertRaises(ValidationError):
            SelfAccountDeletionRequest(password="x", confirmation="DELETE MY ACCOUNT", idempotency_key=self.key, user_id=self.target_id)

    def test_deleted_account_token_is_rejected_immediately(self):
        with patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"}):
            token = create_access_token({"sub": self.target_id})
            self._delete()
            from unittest.mock import AsyncMock
            with patch("database.db.get_database", new=AsyncMock(return_value=self.db)):
                with self.assertRaises(HTTPException) as denied:
                    self.run_async(get_current_user_id(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)))
        self.assertEqual(denied.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
