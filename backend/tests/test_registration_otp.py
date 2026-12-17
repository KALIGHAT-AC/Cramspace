"""Isolated registration OTP tests; no MongoDB or SMTP connection is used."""
import asyncio
import os
import re
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from starlette.requests import Request

from models.user import UserCreate, UserProfile
from routes.auth import login, register, verify_registration
from services.registration_service import RegistrationService, MAX_ATTEMPTS, MAX_EMAIL_SENDS_PER_WINDOW
from utils.auth import hash_password


class FakeResult:
    def __init__(self, matched_count=1):
        self.matched_count = matched_count


class FakeCollection:
    def __init__(self, docs=()):
        self.docs = [deepcopy(doc) for doc in docs]
        self.inserted = []

    async def find_one(self, query, *_args, **_kwargs):
        # Yield so gather-based tests can model requests that both read the
        # pending state before either enters the serialized transaction.
        await asyncio.sleep(0)
        for row in self.docs:
            if self._matches(row, query):
                return deepcopy(row)
        return None

    async def insert_one(self, doc, **_kwargs):
        if any(row.get("_id") == doc.get("_id") for row in self.docs):
            from pymongo.errors import DuplicateKeyError
            raise DuplicateKeyError("duplicate")
        self.docs.append(deepcopy(doc))
        self.inserted.append(deepcopy(doc))

    async def delete_one(self, query, **_kwargs):
        for row in self.docs:
            if self._matches(row, query):
                self.docs.remove(row)
                return FakeResult()
        return FakeResult(0)

    async def find_one_and_update(self, query, update, **_kwargs):
        for row in self.docs:
            if self._matches(row, query):
                before = deepcopy(row)
                for key, value in update.get("$set", {}).items():
                    row[key] = value
                for key in update.get("$unset", {}):
                    row.pop(key, None)
                for key, value in update.get("$inc", {}).items():
                    row[key] = row.get(key, 0) + value
                return deepcopy(row)
        return None

    async def update_one(self, query, update, **_kwargs):
        for row in self.docs:
            if self._matches(row, query):
                for key, value in update.get("$set", {}).items():
                    row[key] = value
                for key in update.get("$unset", {}):
                    row.pop(key, None)
                for key, value in update.get("$inc", {}).items():
                    row[key] = row.get(key, 0) + value
                return FakeResult()
        return FakeResult(0)

    @staticmethod
    def _matches(row, query):
        for key, expected in query.items():
            if key == "$or":
                if not any(FakeCollection._matches(row, clause) for clause in expected):
                    return False
                continue
            actual = row.get(key)
            if isinstance(expected, dict):
                if "$gt" in expected and not (actual is not None and actual > expected["$gt"]):
                    return False
                if "$lte" in expected and not (actual is not None and actual <= expected["$lte"]):
                    return False
                if "$regex" in expected and not re.search(expected["$regex"], str(actual or ""), re.I if "i" in expected.get("$options", "") else 0):
                    return False
            elif actual != expected:
                return False
        return True


class FakeSession:
    def __init__(self, lock=None):
        self.lock = lock or asyncio.Lock()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def with_transaction(self, callback):
        async with self.lock:
            return await callback(self)


class RegistrationOtpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def make_service(self, pending_docs=()):
        self.pending = FakeCollection(pending_docs)
        self.limits = FakeCollection()
        self.users = FakeCollection()
        self.stats = FakeCollection()
        self.transaction_lock = asyncio.Lock()
        self.client = SimpleNamespace(start_session=AsyncMock(return_value=FakeSession(self.transaction_lock)))
        self.db = SimpleNamespace(
            client=self.client, users=self.users, user_stats=self.stats,
            __getitem__=lambda _self, _name: self.pending,
        )
        # Python special-method lookup is on the class, so use a tiny DB adapter.
        class DB:
            def __init__(inner):
                inner.client = self.client
                inner.users = self.users
                inner.user_stats = self.stats
            def __getitem__(inner, name):
                if name == "registration_email_limits":
                    return self.limits
                if name != "pending_registrations":
                    raise KeyError(name)
                return self.pending
        self.db = DB()
        self.email = SimpleNamespace(
            ensure_configured=lambda: None,
            send_registration_otp=AsyncMock(),
        )
        service = RegistrationService(self.db, self.email)
        return service

    async def test_secure_six_digit_generation_supports_leading_zero_and_does_not_create_user(self):
        service = self.make_service()
        registration = UserCreate(email="NEW@Example.COM", in_game_name="Learner1", password="secret-pass")
        with patch("services.registration_service.secrets.randbelow", return_value=7):
            response = await service.initiate(registration)
        self.assertEqual(self.email.send_registration_otp.await_args.args[2], "000007")
        self.assertNotIn("otp", response)
        self.assertEqual(response["email_hint"], "n***@example.com")
        self.assertEqual(self.users.inserted, [])
        saved = self.pending.docs[0]
        self.assertEqual(saved["email"], "new@example.com")
        self.assertNotIn("password", saved)
        self.assertNotIn("otp", saved)
        self.assertNotEqual(saved["password_hash"], "secret-pass")

    async def test_dedicated_hmac_secret_is_stable_and_changes_digest_when_rotated(self):
        registration_id = str(uuid4())
        with patch.dict(os.environ, {"REGISTRATION_OTP_HMAC_SECRET": "StableDedicatedOtpSecret-0123456789-AB"}):
            first = RegistrationService._otp_hash(registration_id, "x@example.com", "001234")
            again = RegistrationService._otp_hash(registration_id, "x@example.com", "001234")
        with patch.dict(os.environ, {"REGISTRATION_OTP_HMAC_SECRET": "RotatedDedicatedOtpSecret-0123456789-AB"}):
            rotated = RegistrationService._otp_hash(registration_id, "x@example.com", "001234")
        self.assertEqual(first, again)
        self.assertNotEqual(first, rotated)

    async def test_existing_registration_uses_generic_response_and_does_not_send_code(self):
        service = self.make_service()
        self.users.find_one = AsyncMock(return_value={"_id": "existing"})
        response = await service.initiate(UserCreate(email="x@example.com", in_game_name="Learner1", password="secret-pass"))
        self.assertIn("registration_id", response)
        self.assertEqual(response["expires_in_seconds"], 300)
        self.email.send_registration_otp.assert_not_awaited()

    async def test_unexpired_pending_registration_is_not_duplicated_or_resent(self):
        now = datetime.now(timezone.utc)
        service = self.make_service([{
            "_id": "x@example.com", "registration_id": str(uuid4()), "email": "x@example.com",
            "in_game_name": "OriginalName", "status": "pending",
            "registration_expires_at": now + timedelta(minutes=10), "otp_hash": "original-digest",
        }])
        await service.initiate(UserCreate(email="x@example.com", in_game_name="NewName", password="secret-pass"))
        self.assertEqual(len(self.pending.docs), 1)
        self.assertEqual(self.pending.docs[0]["in_game_name"], "OriginalName")
        self.assertEqual(self.pending.docs[0]["otp_hash"], "original-digest")
        self.email.send_registration_otp.assert_not_awaited()

    async def test_orphaned_completed_registration_is_replaced_and_sends_new_otp(self):
        now = datetime.now(timezone.utc)
        service = self.make_service([{
            "_id": "x@example.com", "registration_id": str(uuid4()), "email": "x@example.com",
            "in_game_name": "DeletedName", "status": "completed",
            "created_user_id": str(uuid4()), "verified_at": now,
            "registration_expires_at": now + timedelta(minutes=10),
        }])
        with patch("services.registration_service.secrets.randbelow", return_value=321):
            response = await service.initiate(
                UserCreate(email="x@example.com", in_game_name="FreshName", password="secret-pass")
            )
        self.assertEqual(self.email.send_registration_otp.await_count, 1)
        self.assertEqual(self.email.send_registration_otp.await_args.args[0], "x@example.com")
        self.assertEqual(self.email.send_registration_otp.await_args.args[2], "000321")
        self.assertEqual(response["registration_id"], self.pending.docs[0]["registration_id"])
        self.assertEqual(self.pending.docs[0]["status"], "pending")
        self.assertEqual(self.pending.docs[0]["in_game_name"], "FreshName")
        self.assertNotIn("created_user_id", self.pending.docs[0])
        self.assertNotIn("verified_at", self.pending.docs[0])

    async def test_completed_record_for_existing_user_remains_conflict(self):
        user_id = str(uuid4())
        now = datetime.now(timezone.utc)
        service = self.make_service([{
            "_id": "x@example.com", "registration_id": str(uuid4()), "email": "x@example.com",
            "in_game_name": "ExistingName", "status": "completed", "created_user_id": user_id,
            "registration_expires_at": now + timedelta(minutes=10),
        }])
        self.users.docs.append({"_id": "existing-user", "id": user_id, "email": "x@example.com",
                                "normalized_email": "x@example.com", "in_game_name": "ExistingName"})
        before = deepcopy(self.pending.docs)
        await service.initiate(UserCreate(email="x@example.com", in_game_name="Replacement", password="secret-pass"))
        self.assertEqual(self.pending.docs, before)
        self.email.send_registration_otp.assert_not_awaited()

    async def test_expired_registration_is_replaced(self):
        now = datetime.now(timezone.utc)
        service = self.make_service([{
            "_id": "x@example.com", "registration_id": str(uuid4()), "email": "x@example.com",
            "in_game_name": "OldName", "status": "pending",
            "registration_expires_at": now - timedelta(seconds=1), "otp_hash": "expired-digest",
        }])
        with patch("services.registration_service.secrets.randbelow", return_value=42):
            await service.initiate(UserCreate(email="x@example.com", in_game_name="FreshName", password="secret-pass"))
        self.assertEqual(len(self.pending.docs), 1)
        self.assertEqual(self.pending.docs[0]["in_game_name"], "FreshName")
        self.email.send_registration_otp.assert_awaited_once()

    async def test_concurrent_replacement_of_orphaned_completed_registration_sends_once(self):
        now = datetime.now(timezone.utc)
        service = self.make_service([{
            "_id": "x@example.com", "registration_id": str(uuid4()), "email": "x@example.com",
            "in_game_name": "OldName", "status": "completed", "created_user_id": str(uuid4()),
            "registration_expires_at": now + timedelta(minutes=10),
        }])
        with patch("services.registration_service.secrets.randbelow", side_effect=[111, 222]):
            results = await asyncio.gather(*(
                service.initiate(UserCreate(email="x@example.com", in_game_name=f"Name{i}", password="secret-pass"))
                for i in range(2)
            ))
        self.assertEqual(len(self.pending.docs), 1)
        self.assertEqual(self.email.send_registration_otp.await_count, 1)
        self.assertIn(self.pending.docs[0]["in_game_name"], {"Name0", "Name1"})
        self.assertTrue(any(result["registration_id"] == self.pending.docs[0]["registration_id"] for result in results))

    async def test_email_rate_limit_still_blocks_orphaned_completed_replacement(self):
        now = datetime.now(timezone.utc)
        service = self.make_service([{
            "_id": "x@example.com", "registration_id": str(uuid4()), "email": "x@example.com",
            "in_game_name": "OldName", "status": "completed", "created_user_id": str(uuid4()),
            "registration_expires_at": now + timedelta(minutes=10),
        }])
        self.limits.docs.append({
            "_id": service._email_rate_key("x@example.com"),
            "sent_at": [now - timedelta(minutes=index + 1) for index in range(MAX_EMAIL_SENDS_PER_WINDOW)],
            "reservations": [],
            "expires_at": now + timedelta(hours=24),
        })
        with self.assertRaises(HTTPException) as rejected:
            await service.initiate(UserCreate(email="x@example.com", in_game_name="FreshName", password="secret-pass"))
        self.assertEqual(rejected.exception.status_code, 429)
        self.assertEqual(self.pending.docs[0]["status"], "completed")
        self.email.send_registration_otp.assert_not_awaited()

    async def test_mixed_case_legacy_email_is_treated_as_existing_identity(self):
        service = self.make_service()
        self.users.docs.append({"_id": "legacy", "email": "LEARNER@Example.COM"})
        response = await service.initiate(UserCreate(email="Learner@example.com", in_game_name="AnotherOne", password="secret-pass"))
        self.assertIn("registration_id", response)
        self.assertEqual(response["expires_in_seconds"], 300)
        self.email.send_registration_otp.assert_not_awaited()

    async def test_login_finds_legacy_email_with_different_case_without_otp(self):
        service = self.make_service()
        self.users.docs.append({
            "_id": "legacy-user", "id": str(uuid4()), "email": "Learner@Example.COM",
            "in_game_name": "LegacyOne", "password_hash": hash_password("secret-pass"), "is_active": True,
        })
        user = await service.user_service.authenticate_user("LEARNER@example.com", "secret-pass")
        self.assertEqual(user.in_game_name, "LegacyOne")
        self.assertFalse(user.email_verified)
        self.email.send_registration_otp.assert_not_awaited()

    async def test_correct_otp_creates_verified_account_once_and_replay_is_rejected(self):
        now = datetime.now(timezone.utc)
        registration_id = str(uuid4())
        otp = "004201"
        service = self.make_service([{
            "_id": "learner@example.com", "registration_id": registration_id,
            "email": "learner@example.com", "in_game_name": "Learner1",
            "password_hash": hash_password("secret-pass"),
            "otp_hash": RegistrationService._otp_hash(registration_id, "learner@example.com", otp),
            "otp_attempts": 0, "otp_expires_at": now + timedelta(minutes=5),
            "registration_expires_at": now + timedelta(minutes=30), "status": "pending",
        }])
        user = UserProfile(email="learner@example.com", in_game_name="Learner1", password_hash="hashed", email_verified=True)
        service.user_service.create_user = AsyncMock(return_value=user)
        created = await service.verify(registration_id, otp)
        self.assertTrue(created.email_verified)
        service.user_service.create_user.assert_awaited_once()
        self.assertTrue(service.user_service.create_user.await_args.kwargs["email_verified"])
        self.assertEqual(self.pending.docs[0]["status"], "completed")
        self.assertNotIn("otp_hash", self.pending.docs[0])
        with self.assertRaises(HTTPException) as error:
            await service.verify(registration_id, otp)
        self.assertEqual(error.exception.status_code, 410)
        service.user_service.create_user.assert_awaited_once()

    async def test_concurrent_verification_claims_create_only_one_account(self):
        now = datetime.now(timezone.utc)
        registration_id = str(uuid4())
        otp = "333333"
        service = self.make_service([{
            "_id": "learner@example.com", "registration_id": registration_id,
            "email": "learner@example.com", "in_game_name": "Learner1",
            "password_hash": hash_password("secret-pass"),
            "otp_hash": RegistrationService._otp_hash(registration_id, "learner@example.com", otp),
            "otp_attempts": 0, "otp_expires_at": now + timedelta(minutes=5),
            "registration_expires_at": now + timedelta(minutes=30), "status": "pending",
        }])
        user = UserProfile(email="learner@example.com", in_game_name="Learner1", password_hash="hashed", email_verified=True)
        service.user_service.create_user = AsyncMock(return_value=user)
        results = await asyncio.gather(
            service.verify(registration_id, otp),
            service.verify(registration_id, otp),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(result, UserProfile) for result in results), 1)
        self.assertEqual(sum(isinstance(result, HTTPException) for result in results), 1)
        service.user_service.create_user.assert_awaited_once()

    async def test_wrong_code_increments_attempts_and_locks_at_limit(self):
        now = datetime.now(timezone.utc)
        registration_id = str(uuid4())
        service = self.make_service([{
            "_id": "learner@example.com", "registration_id": registration_id,
            "email": "learner@example.com", "in_game_name": "Learner1", "otp_hash": "wrong-hash",
            "otp_attempts": MAX_ATTEMPTS - 1, "send_count": 1,
            "last_sent_at": now - timedelta(seconds=61), "otp_expires_at": now + timedelta(minutes=2),
            "registration_expires_at": now + timedelta(minutes=10), "status": "pending",
        }])
        with self.assertRaises(HTTPException) as error:
            await service.verify(registration_id, "123456")
        self.assertEqual(error.exception.status_code, 429)
        self.assertEqual(self.pending.docs[0]["status"], "pending")
        self.assertNotIn("otp_hash", self.pending.docs[0])
        with patch("services.registration_service.secrets.randbelow", return_value=123456):
            await service.resend(registration_id)
        self.assertEqual(self.pending.docs[0]["otp_attempts"], 0)
        self.assertIn("otp_hash", self.pending.docs[0])

    async def test_expired_otp_is_not_accepted(self):
        now = datetime.now(timezone.utc)
        registration_id = str(uuid4())
        service = self.make_service([{
            "_id": "learner@example.com", "registration_id": registration_id,
            "email": "learner@example.com", "in_game_name": "Learner1", "otp_hash": "any",
            "otp_attempts": 0, "otp_expires_at": now - timedelta(seconds=1),
            "registration_expires_at": now + timedelta(minutes=10), "status": "pending",
        }])
        with self.assertRaises(HTTPException) as error:
            await service.verify(registration_id, "123456")
        self.assertEqual(error.exception.status_code, 410)
        self.assertEqual(self.users.inserted, [])

    async def test_expired_registration_with_mongodb_naive_utc_dates_is_rejected(self):
        registration_id = str(uuid4())
        service = self.make_service([{
            "_id": "learner@example.com", "registration_id": registration_id,
            "email": "learner@example.com", "in_game_name": "Learner1", "otp_hash": "any",
            "otp_attempts": 0, "otp_expires_at": datetime.utcnow() - timedelta(seconds=1),
            "registration_expires_at": datetime.utcnow() - timedelta(seconds=1), "status": "pending",
        }])
        with self.assertRaises(HTTPException) as error:
            await service.verify(registration_id, "123456")
        self.assertEqual(error.exception.status_code, 410)

    async def test_resend_replaces_digest_and_enforces_cooldown(self):
        now = datetime.now(timezone.utc)
        registration_id = str(uuid4())
        old_digest = RegistrationService._otp_hash(registration_id, "learner@example.com", "000010")
        service = self.make_service([{
            "_id": "learner@example.com", "registration_id": registration_id,
            "email": "learner@example.com", "in_game_name": "Learner1", "otp_hash": old_digest,
            "otp_attempts": 0, "send_count": 1, "last_sent_at": now - timedelta(seconds=61),
            "otp_expires_at": now + timedelta(minutes=5), "registration_expires_at": now + timedelta(minutes=10),
            "status": "pending",
        }])
        with patch("services.registration_service.secrets.randbelow", return_value=11):
            await service.resend(registration_id)
        self.assertNotEqual(self.pending.docs[0]["otp_hash"], old_digest)
        self.assertEqual(self.email.send_registration_otp.await_args.args[2], "000011")
        with self.assertRaises(HTTPException) as old_code_error:
            await service.verify(registration_id, "000010")
        self.assertEqual(old_code_error.exception.status_code, 400)
        with self.assertRaises(HTTPException) as error:
            await service.resend(registration_id)
        self.assertEqual(error.exception.status_code, 429)
        self.assertEqual(self.email.send_registration_otp.await_count, 1)

    async def test_email_send_rate_limit_spans_registration_sessions(self):
        service = self.make_service()
        now = datetime.now(timezone.utc)
        for _ in range(5):
            reservation = await service._reserve_email_send("learner@example.com", now)
            await service._finish_email_reservation(reservation, delivered=True)
            now = service._now() + timedelta(seconds=61)
        with self.assertRaises(HTTPException) as error:
            await service._reserve_email_send("learner@example.com", now)
        self.assertEqual(error.exception.status_code, 429)
        self.assertNotIn("learner@example.com", self.limits.docs[0]["_id"])

    async def test_concurrent_email_reservations_respect_global_per_email_limit(self):
        service = self.make_service()
        now = datetime.now(timezone.utc)
        results = await asyncio.gather(*(
            service._reserve_email_send("learner@example.com", now) for _ in range(8)
        ), return_exceptions=True)
        reserved = [result for result in results if isinstance(result, dict)]
        rejected = [result for result in results if isinstance(result, HTTPException)]
        self.assertEqual(len(reserved), 5)
        self.assertEqual(len(rejected), 3)
        self.assertEqual(len(self.limits.docs[0]["reservations"]), 5)

    async def test_failed_resend_releases_email_quota_and_restores_old_code(self):
        now = datetime.now(timezone.utc)
        registration_id = str(uuid4())
        old_digest = RegistrationService._otp_hash(registration_id, "learner@example.com", "000010")
        service = self.make_service([{
            "_id": "learner@example.com", "registration_id": registration_id,
            "email": "learner@example.com", "in_game_name": "Learner1", "otp_hash": old_digest,
            "otp_attempts": 2, "send_count": 1, "last_sent_at": now - timedelta(seconds=61),
            "otp_created_at": now - timedelta(minutes=1), "otp_expires_at": now + timedelta(minutes=4),
            "registration_expires_at": now + timedelta(minutes=10), "status": "pending",
        }])
        from services.email_service import EmailDeliveryError
        self.email.send_registration_otp.side_effect = EmailDeliveryError("safe")
        with patch("services.registration_service.secrets.randbelow", return_value=11):
            with self.assertRaises(HTTPException):
                await service.resend(registration_id)
        self.assertEqual(self.pending.docs[0]["otp_hash"], old_digest)
        self.assertEqual(self.pending.docs[0]["otp_attempts"], 2)
        self.assertEqual(self.pending.docs[0]["send_count"], 1)
        self.assertEqual(self.limits.docs[0]["sent_at"], [])
        self.assertEqual(self.limits.docs[0]["reservations"], [])

    async def test_failed_email_dispatch_releases_rate_reservation_and_pending_record(self):
        from services.email_service import EmailDeliveryError
        service = self.make_service()
        self.email.send_registration_otp.side_effect = EmailDeliveryError("sanitized")
        with self.assertRaises(HTTPException):
            await service.initiate(UserCreate(email="new@example.com", in_game_name="Learner1", password="secret-pass"))
        self.assertEqual(self.limits.docs[0]["sent_at"], [])
        self.assertEqual(self.limits.docs[0]["reservations"], [])
        self.assertEqual(self.pending.docs, [])

    async def test_registration_recovery_reports_server_deadlines_without_token(self):
        now = datetime.now(timezone.utc)
        registration_id = str(uuid4())
        service = self.make_service([{
            "_id": "learner@example.com", "registration_id": registration_id,
            "email": "learner@example.com", "status": "pending", "last_sent_at": now,
            "otp_expires_at": now + timedelta(minutes=5),
            "registration_expires_at": now + timedelta(minutes=30),
        }])
        state = await service.recover(registration_id)
        self.assertEqual(state["state"], "pending")
        self.assertIn("otp_expires_at", state)
        self.assertNotIn("access_token", state)

    async def test_registration_recovery_reports_expired_and_completed_states(self):
        now = datetime.now(timezone.utc)
        expired_id, completed_id = str(uuid4()), str(uuid4())
        service = self.make_service([
            {"_id": "expired@example.com", "registration_id": expired_id, "email": "expired@example.com",
             "status": "pending", "registration_expires_at": now - timedelta(seconds=1)},
            {"_id": "done@example.com", "registration_id": completed_id, "email": "done@example.com",
             "status": "completed", "registration_expires_at": now + timedelta(minutes=5)},
        ])
        self.assertEqual((await service.recover(expired_id))["state"], "expired")
        self.assertEqual((await service.recover(completed_id))["state"], "completed")

    async def test_concurrent_resends_only_rotate_and_dispatch_one_code(self):
        now = datetime.now(timezone.utc)
        registration_id = str(uuid4())
        digest = RegistrationService._otp_hash(registration_id, "learner@example.com", "000010")
        service = self.make_service([{
            "_id": "learner@example.com", "registration_id": registration_id,
            "email": "learner@example.com", "in_game_name": "Learner1", "otp_hash": digest,
            "otp_attempts": 0, "send_count": 1, "last_sent_at": now - timedelta(seconds=61),
            "otp_expires_at": now + timedelta(minutes=4), "registration_expires_at": now + timedelta(minutes=10),
            "status": "pending",
        }])
        with patch("services.registration_service.secrets.randbelow", side_effect=[11, 12]):
            outcomes = await asyncio.gather(
                service.resend(registration_id), service.resend(registration_id), return_exceptions=True
            )
        self.assertEqual(sum(isinstance(value, dict) for value in outcomes), 1)
        self.assertEqual(sum(isinstance(value, HTTPException) for value in outcomes), 1)
        self.assertEqual(self.email.send_registration_otp.await_count, 1)
        self.assertEqual(self.pending.docs[0]["send_count"], 2)

    async def test_normal_login_does_not_call_registration_or_email_services(self):
        user = UserProfile(email="existing@example.com", in_game_name="Existing", password_hash="hash")
        user_service = SimpleNamespace(authenticate_user=AsyncMock(return_value=user))
        with patch("routes.auth.create_access_token", return_value="test-token"), patch("routes.auth.get_jwt_secret"):
            response = await login(SimpleNamespace(email="existing@example.com", password="pw"), user_service)
        self.assertEqual(response["access_token"], "test-token")
        user_service.authenticate_user.assert_awaited_once_with("existing@example.com", "pw")

    async def test_registration_initiation_returns_pending_state_without_a_token(self):
        service = SimpleNamespace(initiate=AsyncMock(return_value={
            "registration_id": str(uuid4()), "email_hint": "l***@example.com",
            "expires_in_seconds": 300, "resend_after_seconds": 60,
        }))
        with patch("routes.auth.get_jwt_secret"):
            response = await register(
                UserCreate(email="learner@example.com", in_game_name="Learner1", password="secret-pass"),
                service,
            )
        self.assertIn("registration_id", response)
        self.assertNotIn("access_token", response)
        service.initiate.assert_awaited_once()

    async def test_auth_validation_errors_do_not_echo_submitted_password(self):
        from server import redact_developer_account_creation_validation

        secret = "NeverEchoThisRegistrationPassword"
        request = Request({
            "type": "http", "method": "POST", "path": "/api/auth/register",
            "raw_path": b"/api/auth/register", "query_string": b"",
            "headers": [], "server": ("testserver", 80), "scheme": "http",
            "client": ("127.0.0.1", 1234), "http_version": "1.1",
        })
        error = RequestValidationError([{
            "loc": ("body", "password"), "msg": "invalid", "type": "value_error",
            "input": secret,
        }])
        response = await redact_developer_account_creation_validation(request, error)
        self.assertNotIn(secret.encode(), response.body)


if __name__ == "__main__":
    unittest.main()
