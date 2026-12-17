"""Isolated security regression checks; these tests never connect to MongoDB."""
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from models.user import UserCreate
from routes import admin as admin_routes
from routes.auth import register
from services.user_service import UserService
from utils.auth import (
    create_access_token,
    get_current_user_id,
    get_jwt_secret,
    verify_token,
)


def run_immediately(coroutine):
    """Run async test code that only awaits immediate in-memory fakes."""
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    raise AssertionError("Isolated test coroutine unexpectedly performed asynchronous I/O")


class FakeCollection:
    def __init__(self):
        self.documents = []

    async def find_one(self, query):
        return None

    async def insert_one(self, document):
        self.documents.append(document)


class FakeDatabase:
    def __init__(self):
        self.users = FakeCollection()
        self.user_stats = FakeCollection()


class SecurityFoundationTests(unittest.TestCase):
    def test_jwt_operations_require_configured_secret_and_preserve_contract(self):
        with patch.dict(os.environ, {"JWT_SECRET": ""}):
            with self.assertRaisesRegex(RuntimeError, "JWT_SECRET"):
                get_jwt_secret()
            with self.assertRaisesRegex(RuntimeError, "JWT_SECRET"):
                create_access_token({"sub": "user-1"})

        with patch.dict(os.environ, {"JWT_SECRET": "x" * 40}):
            with self.assertRaisesRegex(RuntimeError, "16 distinct characters"):
                get_jwt_secret()

        with patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"}):
            token = create_access_token({"sub": "user-1"})
            self.assertEqual(verify_token(token)["sub"], "user-1")

    def test_missing_secret_aborts_app_startup_before_database_connection(self):
        import server

        with patch.dict(os.environ, {"JWT_SECRET": ""}):
            with self.assertRaisesRegex(RuntimeError, "JWT_SECRET"):
                run_immediately(server.startup_event())

    def test_registration_service_never_prints_password_or_hash(self):
        import services.user_service as user_service_module
        from tests.test_developer_user_creation import FakeDatabase as TransactionalFakeDatabase

        password = "NeverLogThisPassword!"
        password_hash = "test-only-hash-that-must-not-be-logged"
        service = UserService(TransactionalFakeDatabase())

        async def create_with_transaction():
            session = await service.db.client.start_session()
            async with session:
                return await service.create_user(
                    UserCreate(email="person@example.com", password=password, in_game_name="Learner"),
                    session=session,
                )

        output = StringIO()
        with patch.object(user_service_module, "hash_password", return_value=password_hash):
            with redirect_stdout(output), redirect_stderr(output):
                import asyncio
                asyncio.run(create_with_transaction())
        self.assertNotIn(password, output.getvalue())
        self.assertNotIn(password_hash, output.getvalue())

    def test_registration_internal_error_is_generic_and_not_logged(self):
        class BrokenRegistrationService:
            async def initiate(self, _user_data):
                raise RuntimeError("internal failure containing NeverLogThisPassword!")

        output = StringIO()
        with patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"}):
            with redirect_stdout(output), redirect_stderr(output):
                with self.assertRaises(HTTPException) as caught:
                    run_immediately(
                        register(
                            UserCreate(
                                email="person@example.com",
                                password="NeverLogThisPassword!",
                                in_game_name="Learner",
                            ),
                            BrokenRegistrationService(),
                        )
                    )
        self.assertEqual(caught.exception.status_code, 500)
        self.assertEqual(caught.exception.detail, "Registration could not be started.")
        self.assertNotIn("NeverLogThisPassword!", output.getvalue())
        self.assertNotIn("internal failure", output.getvalue())

    def test_admin_endpoints_require_fail_closed_authorization_dependency(self):
        from fastapi.routing import APIRoute

        for route in admin_routes.router.routes:
            if isinstance(route, APIRoute):
                dependency_calls = [dependency.call for dependency in route.dependant.dependencies]
                self.assertIn(admin_routes.require_admin_configuration, dependency_calls)
                self.assertLess(
                    dependency_calls.index(admin_routes.require_admin_configuration),
                    dependency_calls.index(admin_routes.get_data_service),
                )

        with self.assertRaises(HTTPException) as caught:
            admin_routes.require_admin_configuration()
        self.assertEqual(caught.exception.status_code, 503)
        self.assertIn("administrator authorization mechanism", caught.exception.detail)

    def test_existing_bearer_dependency_still_accepts_and_rejects_tokens(self):
        import server
        from fastapi.routing import APIRoute

        protected_methods = {
            ("/api/auth/me", "GET"),
            ("/api/quiz/questions/{subject_id}/{chapter_id}", "GET"),
            ("/api/quiz/submit", "POST"),
        }
        routes = {
            (route.path, method): route
            for route in server.app.routes
            if isinstance(route, APIRoute)
            for method in route.methods
            if (route.path, method) in protected_methods
        }
        self.assertEqual(set(routes), protected_methods)
        for route in routes.values():
            dependency_calls = {dependency.call for dependency in route.dependant.dependencies}
            self.assertIn(get_current_user_id, dependency_calls)

        deletion_route = next(
            route for route in server.app.routes
            if isinstance(route, APIRoute) and route.path == "/api/auth/me" and "DELETE" in route.methods
        )
        from utils.auth import get_deletion_subject
        deletion_dependencies = {dependency.call for dependency in deletion_route.dependant.dependencies}
        self.assertIn(get_deletion_subject, deletion_dependencies)
        self.assertNotIn(get_current_user_id, deletion_dependencies)

        with patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"}):
            token = create_access_token({"sub": "user-1"})
            users = SimpleNamespace(find_one=AsyncMock(return_value={"_id": "mongo-user"}))
            with patch("database.db.get_database", new=AsyncMock(return_value=SimpleNamespace(users=users))):
                user_id = run_immediately(
                    get_current_user_id(
                        HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
                    )
                )
            self.assertEqual(user_id, "user-1")

            with self.assertRaises(HTTPException) as caught:
                run_immediately(
                    get_current_user_id(
                        HTTPAuthorizationCredentials(scheme="Bearer", credentials="invalid-token")
                    )
                )
        self.assertEqual(caught.exception.status_code, 401)

    def test_cors_origins_are_explicit_configurable_and_reject_wildcard(self):
        import server

        with patch.dict(os.environ, {"FRONTEND_ORIGINS": "https://school.example, http://localhost:5173/"}):
            self.assertEqual(
                server.get_allowed_origins(),
                ["http://localhost:5173", "https://school.example"],
            )
        with patch.dict(os.environ, {"FRONTEND_ORIGINS": "*"}):
            with self.assertRaisesRegex(ValueError, "explicit origins"):
                server.get_allowed_origins()


if __name__ == "__main__":
    unittest.main()
