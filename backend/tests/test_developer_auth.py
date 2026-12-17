"""Isolated tests for the private developer identity boundary."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.routing import APIRoute
from starlette.requests import Request

from routes import developer as developer_routes
from utils.auth import create_access_token, get_current_user_id, security
from utils.developer_auth import DEVELOPER_IDS_ENV, get_developer_user_ids, require_developer


def run_immediately(coroutine):
    """Run async code that only awaits immediate in-memory fakes."""
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    raise AssertionError("Isolated developer-auth test unexpectedly performed asynchronous I/O")


class DeveloperAuthTests(unittest.TestCase):
    def setUp(self):
        self.developer_id = str(uuid4())
        self.user_service = Mock()
        self.user_service.get_user_by_id = AsyncMock()
        self.user_service.get_user_by_id.return_value = SimpleNamespace(id=self.developer_id)

    def test_valid_allowlisted_active_developer_is_authorized(self):
        with patch.dict(os.environ, {DEVELOPER_IDS_ENV: self.developer_id}):
            result = run_immediately(require_developer(self.developer_id, self.user_service))
        self.assertEqual(result, self.developer_id)
        self.user_service.get_user_by_id.assert_called_once_with(self.developer_id)

    def test_ordinary_authenticated_user_is_denied_even_if_profile_claims_developer(self):
        ordinary_id = str(uuid4())
        service = Mock()
        service.get_user_by_id = AsyncMock(return_value=SimpleNamespace(id=ordinary_id, is_developer=True))
        with patch.dict(os.environ, {DEVELOPER_IDS_ENV: self.developer_id}):
            with self.assertRaises(HTTPException) as caught:
                run_immediately(require_developer(ordinary_id, service))
        self.assertEqual(caught.exception.status_code, 403)
        service.get_user_by_id.assert_not_awaited()

    def test_unknown_and_inactive_allowlisted_accounts_are_denied(self):
        # The service's active-only lookup returns None for both an unknown ID
        # and a known but inactive account.
        for account_state in ("unknown", "inactive"):
            with self.subTest(account_state=account_state):
                self.user_service.get_user_by_id.return_value = None
                with patch.dict(os.environ, {DEVELOPER_IDS_ENV: self.developer_id}):
                    with self.assertRaises(HTTPException) as caught:
                        run_immediately(require_developer(self.developer_id, self.user_service))
                self.assertEqual(caught.exception.status_code, 403)

    def test_missing_allowlist_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(HTTPException) as caught:
                get_developer_user_ids()
        self.assertEqual(caught.exception.status_code, 503)

    def test_malformed_or_duplicated_allowlist_fails_closed(self):
        for value in ("not-a-uuid", f"{self.developer_id},", f"{self.developer_id},{self.developer_id}"):
            with self.subTest(value="redacted configuration"):
                with patch.dict(os.environ, {DEVELOPER_IDS_ENV: value}):
                    with self.assertRaises(HTTPException) as caught:
                        get_developer_user_ids()
                self.assertEqual(caught.exception.status_code, 503)

    def test_allowlist_and_errors_never_echo_configured_identifiers(self):
        with patch.dict(os.environ, {DEVELOPER_IDS_ENV: "not-a-uuid"}):
            with self.assertRaises(HTTPException) as caught:
                get_developer_user_ids()
        self.assertNotIn("not-a-uuid", caught.exception.detail)

    def test_missing_bearer_credentials_preserve_existing_401(self):
        request = Request({
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/developer/me",
            "raw_path": b"/api/developer/me",
            "query_string": b"",
            "headers": [],
            "client": ("testclient", 123),
            "server": ("testserver", 80),
        })
        with self.assertRaises(HTTPException) as caught:
            run_immediately(security(request))
        self.assertEqual(caught.exception.status_code, 401)

    def test_valid_student_bearer_authentication_contract_is_unchanged(self):
        with patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"}):
            token = create_access_token({"sub": self.developer_id})
            from fastapi.security import HTTPAuthorizationCredentials
            users = SimpleNamespace(find_one=AsyncMock(return_value={"_id": "mongo-user"}))
            with patch("database.db.get_database", new=AsyncMock(return_value=SimpleNamespace(users=users))):
                user_id = run_immediately(get_current_user_id(
                    HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
                ))
        self.assertEqual(user_id, self.developer_id)

    def test_capability_route_is_namespaced_and_backend_guarded(self):
        route = next(route for route in developer_routes.router.routes if isinstance(route, APIRoute) and route.path == "/me")
        self.assertEqual(route.path, "/me")
        self.assertEqual(route.methods, {"GET"})
        dependency_calls = {dependency.call for dependency in route.dependant.dependencies}
        self.assertIn(require_developer, dependency_calls)
        response = run_immediately(developer_routes.developer_capability(self.developer_id))
        self.assertEqual(response, {"developer_access": True})

    def test_database_verification_failure_fails_closed_without_details(self):
        service = Mock()

        async def fail_lookup(_user_id):
            raise RuntimeError("sensitive internal database detail")

        service.get_user_by_id = AsyncMock(side_effect=fail_lookup)
        with patch.dict(os.environ, {DEVELOPER_IDS_ENV: self.developer_id}):
            with self.assertRaises(HTTPException) as caught:
                run_immediately(require_developer(self.developer_id, service))
        self.assertEqual(caught.exception.status_code, 503)
        self.assertNotIn("sensitive internal database detail", caught.exception.detail)


if __name__ == "__main__":
    unittest.main()
