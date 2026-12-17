"""Isolated tests for developer-provisioned student accounts."""
import asyncio
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import ValidationError

from models.developer import DeveloperUserCreateRequest
from routes import developer as developer_routes
from services.developer_user_creation_service import DeveloperUserCreationService
from utils.developer_auth import require_developer
from services.balance_history_service import META_ID


class Collection:
    def __init__(self):
        self.documents = []

    async def find_one(self, query, **_kwargs):
        return copy.deepcopy(next((row for row in self.documents if all(row.get(k) == v for k, v in query.items())), None))

    async def insert_one(self, document, **_kwargs):
        if "email" in document and any(row.get("email") == document["email"] for row in self.documents):
            from pymongo.errors import DuplicateKeyError
            raise DuplicateKeyError("duplicate email")
        if "in_game_name" in document and any(row.get("in_game_name") == document["in_game_name"] for row in self.documents):
            from pymongo.errors import DuplicateKeyError
            raise DuplicateKeyError("duplicate username")
        if "idempotency_key" in document and any(
            row.get("developer_user_id") == document.get("developer_user_id")
            and row.get("idempotency_key") == document["idempotency_key"]
            for row in self.documents
        ):
            from pymongo.errors import DuplicateKeyError
            raise DuplicateKeyError("duplicate idempotency key")
        document = copy.deepcopy(document)
        document.setdefault("_id", str(uuid4()))
        self.documents.append(document)

    async def update_one(self, query, update, **_kwargs):
        row = next((row for row in self.documents if all(
            (key not in row if isinstance(value, dict) and value.get("$exists") is False else row.get(key) == value)
            for key, value in query.items()
        )), None)
        if row is None:
            return SimpleNamespace(matched_count=0)
        row.update(copy.deepcopy(update.get("$set", {})))
        for field in update.get("$currentDate", {}):
            from datetime import datetime, timezone
            row[field] = datetime.now(timezone.utc)
        return SimpleNamespace(matched_count=1)

    async def find_one_and_update(self, query, update, **_kwargs):
        row = next((row for row in self.documents if all(
            (key not in row if isinstance(value, dict) and value.get("$exists") is False else row.get(key) == value)
            for key, value in query.items()
        )), None)
        if row is None:
            return None
        row.update(copy.deepcopy(update.get("$set", {})))
        for field in update.get("$currentDate", {}):
            from datetime import datetime, timezone
            row[field] = datetime.now(timezone.utc)
        return copy.deepcopy(row)


class Session:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        await self.db.lock.acquire()
        return self

    async def __aexit__(self, *_args):
        self.db.lock.release()
        return False

    async def with_transaction(self, callback):
        before = {name: copy.deepcopy(collection.documents) for name, collection in self.db.collections.items()}
        try:
            result = await callback(self)
            if self.db.fail_transaction:
                raise RuntimeError("simulated transaction failure")
            return result
        except Exception:
            for name, documents in before.items():
                self.db.collections[name].documents = documents
            raise


class Client:
    def __init__(self, db):
        self.db = db

    async def start_session(self):
        return Session(self.db)


class FakeDatabase:
    def __init__(self):
        self.users = Collection()
        self.user_stats = Collection()
        self.developer_user_creation_audit = Collection()
        self.collections = {
            "users": self.users,
            "user_stats": self.user_stats,
            "developer_user_creation_audit": self.developer_user_creation_audit,
            "balance_history_meta": Collection(),
            "cramcoin_balance_baselines": Collection(),
            "cramcoin_balance_events": Collection(),
        }
        self.collections["balance_history_meta"].documents.append({
            "_id": META_ID, "status": "active",
        })
        self.client = Client(self)
        self.lock = asyncio.Lock()
        self.fail_transaction = False

    def __getitem__(self, name):
        if name not in self.collections:
            self.collections[name] = Collection()
        return self.collections[name]


class DeveloperUserCreationTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDatabase()
        self.service = DeveloperUserCreationService(self.db)
        self.developer_id = str(uuid4())
        self.jwt_secret = patch.dict("os.environ", {"JWT_SECRET": "TestOnlySigningSecretValue-0123456789-AB"})
        self.jwt_secret.start()
        self.addCleanup(self.jwt_secret.stop)

    def request(self, **overrides):
        values = {
            "username": "NewLearner",
            "email": "learner@example.com",
            "password": "SecurePass123",
            "idempotency_key": str(uuid4()),
        }
        values.update(overrides)
        return DeveloperUserCreateRequest(**values)

    def create(self, request):
        return asyncio.run(self.service.create_user(self.developer_id, request))

    def test_success_initializes_account_stats_and_unverified_email_without_plaintext(self):
        with patch("services.user_service.hash_password", return_value="hashed-only"):
            result = self.create(self.request())
        stored_user = self.db.users.documents[0]
        self.assertEqual(result["username"], "NewLearner")
        self.assertEqual(result["email_verified"], False)
        self.assertEqual(result["cramcoins"], 0)
        self.assertEqual(result["level"], "Novice")
        self.assertEqual(result["level_progression_points"], 0)
        self.assertEqual(stored_user["password_hash"], "hashed-only")
        self.assertEqual(stored_user["email"], "learner@example.com")
        self.assertEqual(stored_user["normalized_email"], "learner@example.com")
        self.assertNotIn("SecurePass123", repr(stored_user))
        self.assertNotIn("password", self.db.developer_user_creation_audit.documents[0])
        self.assertNotIn("password_hash", self.db.developer_user_creation_audit.documents[0])
        self.assertEqual(len(self.db.user_stats.documents), 1)
        self.assertEqual(self.db.user_stats.documents[0]["user_id"], result["id"])
        self.assertEqual(self.db.developer_user_creation_audit.documents[0]["creation_source"], "developer_dashboard")
        baseline = self.db["cramcoin_balance_baselines"].documents[0]
        self.assertEqual((baseline["user_id"], baseline["balance"], baseline["revision"]),
                         (result["id"], 0, 0))

    def test_missing_email_gets_internal_non_deliverable_identifier(self):
        with patch("services.user_service.hash_password", return_value="hashed-only"):
            result = self.create(self.request(email=None))
        self.assertRegex(result["email"], r"^provisioned\+[0-9a-f]{24}@example\.com$")
        self.assertFalse(result["email_verified"])

    def test_same_idempotency_key_replays_without_duplicate_records(self):
        request = self.request()
        with patch("services.user_service.hash_password", return_value="hashed-only"):
            first = self.create(request)
            replay = self.create(request)
        self.assertEqual(first, replay)
        self.assertEqual((len(self.db.users.documents), len(self.db.user_stats.documents), len(self.db.developer_user_creation_audit.documents)), (1, 1, 1))

    def test_idempotency_key_conflict_with_changed_payload_is_rejected(self):
        key = str(uuid4())
        with patch("services.user_service.hash_password", return_value="hashed-only"):
            self.create(self.request(idempotency_key=key))
            with self.assertRaises(HTTPException) as conflict:
                self.create(self.request(username="OtherLearner", idempotency_key=key))
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertEqual(len(self.db.users.documents), 1)

    def test_concurrent_duplicate_key_creates_one_account(self):
        request = self.request()

        async def both():
            with patch("services.user_service.hash_password", return_value="hashed-only"):
                return await asyncio.gather(
                    self.service.create_user(self.developer_id, request),
                    self.service.create_user(self.developer_id, request),
                )

        results = asyncio.run(both())
        self.assertEqual(results[0], results[1])
        self.assertEqual((len(self.db.users.documents), len(self.db.user_stats.documents), len(self.db.developer_user_creation_audit.documents)), (1, 1, 1))

    def test_duplicate_email_or_username_is_rejected_without_touching_existing_account(self):
        with patch("services.user_service.hash_password", return_value="hash"):
            self.create(self.request())
        snapshot = copy.deepcopy(self.db.users.documents)
        with self.assertRaises(HTTPException) as email_error:
            self.create(self.request(username="AnotherName"))
        self.assertEqual(email_error.exception.status_code, 400)
        with self.assertRaises(HTTPException) as name_error:
            self.create(self.request(email="other@example.com"))
        self.assertEqual(name_error.exception.status_code, 400)
        self.assertEqual(self.db.users.documents, snapshot)

    def test_request_validation_reuses_registration_rules_and_forbids_extra_fields(self):
        invalid = (
            {"username": "ab", "email": "valid@example.com", "password": "goodpass", "idempotency_key": str(uuid4())},
            {"username": "Learner", "email": "bad-email", "password": "goodpass", "idempotency_key": str(uuid4())},
            {"username": "Learner", "email": "valid@example.com", "password": "123", "idempotency_key": str(uuid4())},
            {"username": "Learner", "email": "valid@example.com", "password": "goodpass", "idempotency_key": "invalid"},
            {"username": "Learner", "email": "valid@example.com", "password": "goodpass", "idempotency_key": str(uuid4()), "is_developer": True},
        )
        for payload in invalid:
            with self.assertRaises(ValidationError):
                DeveloperUserCreateRequest.model_validate(payload)

    def test_route_is_developer_protected_and_response_model_is_safe(self):
        route = next(
            item for item in developer_routes.router.routes
            if isinstance(item, APIRoute) and item.path == "/users" and "POST" in item.methods
        )
        self.assertIn(require_developer, {dependency.call for dependency in route.dependant.dependencies})
        response_fields = route.response_model.model_fields
        self.assertNotIn("password", response_fields)
        self.assertNotIn("password_hash", response_fields)

    def test_transaction_failure_rolls_back_account_stats_and_audit(self):
        self.db.fail_transaction = True
        with patch("services.user_service.hash_password", return_value="hash"):
            with self.assertRaises(HTTPException) as caught:
                self.create(self.request())
        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(self.db.users.documents, [])
        self.assertEqual(self.db.user_stats.documents, [])
        self.assertEqual(self.db.developer_user_creation_audit.documents, [])

    def test_account_creation_fails_closed_and_rolls_back_when_history_is_not_active(self):
        self.db["balance_history_meta"].documents[0]["status"] = "initializing"

        with patch("services.user_service.hash_password", return_value="hashed-only"):
            with self.assertRaises(HTTPException) as failure:
                self.create(self.request())

        self.assertEqual(failure.exception.status_code, 503)
        self.assertEqual(self.db.users.documents, [])
        self.assertEqual(self.db.user_stats.documents, [])
        self.assertEqual(self.db["cramcoin_balance_baselines"].documents, [])
        self.assertEqual(self.db.developer_user_creation_audit.documents, [])

    def test_validation_error_redaction_does_not_echo_password(self):
        from server import redact_developer_account_creation_validation

        secret = "short-secret"
        request = SimpleNamespace(method="POST", url=SimpleNamespace(path="/api/developer/users"))
        errors = [{"type": "string_too_short", "loc": ("body", "password"), "msg": "String should have at least 6 characters", "input": secret}]
        response = asyncio.run(redact_developer_account_creation_validation(request, RequestValidationError(errors)))
        self.assertNotIn(secret.encode(), response.body)
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
