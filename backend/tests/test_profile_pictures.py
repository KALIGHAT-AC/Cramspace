"""Isolated tests for authenticated profile-picture persistence and serving."""
import asyncio
import io
import json
import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from PIL import Image

from models.user import UserProfile
from routes import auth, profile_pictures
from services.user_service import UserService
from utils.auth import get_current_user_id
from services.user_service import get_user_service


def make_image(fmt="PNG"):
    stream = io.BytesIO()
    Image.new("RGB", (4, 3), color=(10, 80, 120)).save(stream, format=fmt)
    return stream.getvalue()


class UserCollection:
    def __init__(self, records):
        self.records = deepcopy(records)

    async def find_one(self, query, *_args, **_kwargs):
        return deepcopy(next((row for row in self.records if all(row.get(k) == v for k, v in query.items())), None))

    async def update_one(self, query, update, **_kwargs):
        row = next((row for row in self.records if all(row.get(k) == v for k, v in query.items())), None)
        if not row:
            return SimpleNamespace(matched_count=0)
        row.update(deepcopy(update.get("$set", {})))
        for key in update.get("$unset", {}):
            row.pop(key, None)
        return SimpleNamespace(matched_count=1)

    def find(self, query, projection):
        return UserCursor([row for row in self.records if row.get("is_active")], projection)


class UserCursor:
    def __init__(self, records, projection):
        self.records = records
        self.projection = projection

    def sort(self, *_args):
        return self

    def skip(self, amount):
        self.records = self.records[amount:]
        return self

    def limit(self, amount):
        self.records = self.records[:amount]
        return self

    def __aiter__(self):
        self.index = 0
        return self

    async def __anext__(self):
        if self.index >= len(self.records):
            raise StopAsyncIteration
        row = self.records[self.index]
        self.index += 1
        return {key: row[key] for key, include in self.projection.items() if include and key in row}


class ProfilePictureTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp_dir.name)
        self.user_a = str(uuid4())
        self.user_b = str(uuid4())
        records = []
        for user_id, email, name in ((self.user_a, "a@example.com", "LearnerA"), (self.user_b, "b@example.com", "LearnerB")):
            profile = UserProfile(id=user_id, email=email, in_game_name=name, password_hash="hash")
            record = profile.model_dump()
            record["_id"] = f"mongo-{user_id}"
            records.append(record)
        self.db = SimpleNamespace(users=UserCollection(records), user_stats=SimpleNamespace())
        app = FastAPI()
        app.include_router(auth.router, prefix="/api/auth")
        app.include_router(profile_pictures.router, prefix="/api/uploads/profile-pictures")

        async def current_user_id(request: Request):
            token = request.headers.get("authorization", "")
            if token == "Bearer user-a":
                return self.user_a
            if token == "Bearer user-b":
                return self.user_b
            raise HTTPException(status_code=401, detail="Not authenticated")

        async def user_service():
            return UserService(self.db)

        app.dependency_overrides[get_current_user_id] = current_user_id
        app.dependency_overrides[get_user_service] = user_service
        self.app = app
        self.storage_patch = patch.dict("os.environ", {"PROFILE_PICTURE_STORAGE_DIR": str(self.directory)})
        self.storage_patch.start()

    def tearDown(self):
        self.storage_patch.stop()
        self.temp_dir.cleanup()

    def request(self, method, path, payload=b"", token="user-a", filename="picture.png", content_type="image/png"):
        boundary = f"----profile-picture-{uuid4().hex}"
        body = b""
        headers = []
        if method == "POST":
            body = (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
                f"Content-Type: {content_type}\r\n\r\n".encode("latin-1")
                + payload + f"\r\n--{boundary}--\r\n".encode("latin-1")
            )
            headers.extend([
                (b"content-type", f"multipart/form-data; boundary={boundary}".encode()),
                (b"content-length", str(len(body)).encode()),
            ])
        if token:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
            "query_string": b"", "headers": headers, "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }
        messages, delivered = [], False

        async def receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        asyncio.run(self.app(scope, receive, send))
        start = next(message for message in messages if message["type"] == "http.response.start")
        content = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
        response_headers = {key.decode().lower(): value.decode() for key, value in start.get("headers", [])}
        try:
            data = json.loads(content) if content and response_headers.get("content-type", "").startswith("application/json") else None
        except (ValueError, UnicodeDecodeError):
            data = None
        return SimpleNamespace(status_code=start["status"], headers=response_headers, content=content, json=lambda: data)

    def test_authenticated_upload_persists_and_is_retrievable_across_profile_reads(self):
        uploaded = self.request("POST", "/api/auth/me/profile-picture", make_image(), token="user-a")
        self.assertEqual(uploaded.status_code, 200)
        image_url = uploaded.json()["profile_picture_url"]
        self.assertRegex(image_url, r"^/api/uploads/profile-pictures/[0-9a-f]{32}\.png$")

        # A newly constructed service reads the same persisted user record.
        from services.user_service import UserService
        profile = asyncio.run(UserService(self.db).get_user_response(self.user_a))
        self.assertEqual(profile.profile_picture_url, image_url)
        served = self.request("GET", image_url, token=None)
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served.headers["content-type"], "image/png")
        self.assertEqual(served.headers["x-content-type-options"], "nosniff")

    def test_upload_requires_authentication_and_is_scoped_to_authenticated_user(self):
        denied = self.request("POST", "/api/auth/me/profile-picture", make_image(), token=None)
        self.assertEqual(denied.status_code, 401)
        first = self.request("POST", "/api/auth/me/profile-picture", make_image(), token="user-a")
        second = self.request("POST", "/api/auth/me/profile-picture", make_image("JPEG"), token="user-b")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertNotEqual(first.json()["profile_picture_url"], second.json()["profile_picture_url"])
        stored_a = next(row for row in self.db.users.records if row["id"] == self.user_a)
        stored_b = next(row for row in self.db.users.records if row["id"] == self.user_b)
        self.assertEqual(stored_a["profile_picture_url"], first.json()["profile_picture_url"])
        self.assertEqual(stored_b["profile_picture_url"], second.json()["profile_picture_url"])

    def test_invalid_and_oversized_images_are_rejected(self):
        invalid = self.request("POST", "/api/auth/me/profile-picture", b"not an image")
        oversized = self.request("POST", "/api/auth/me/profile-picture", b"x" * (5 * 1024 * 1024 + 1))
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(oversized.status_code, 413)
        self.assertEqual(self.db.users.records[0].get("profile_picture_url"), None)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_replacement_and_removal_use_initials_compatible_profile_data(self):
        first = self.request("POST", "/api/auth/me/profile-picture", make_image())
        second = self.request("POST", "/api/auth/me/profile-picture", make_image("WEBP"))
        self.assertNotEqual(first.json()["profile_picture_url"], second.json()["profile_picture_url"])
        self.assertEqual(self.db.users.records[0]["profile_picture_url"], second.json()["profile_picture_url"])

        removed = self.request("DELETE", "/api/auth/me/profile-picture")
        self.assertEqual(removed.status_code, 200)
        self.assertIsNone(removed.json()["profile_picture_url"])
        self.assertNotIn("profile_picture_url", self.db.users.records[0])
        profile = self.request("GET", "/api/auth/me")
        self.assertEqual(profile.status_code, 200)
        self.assertIsNone(profile.json()["profile_picture_url"])
        # Old files are retained so cached or historical references cannot break.
        self.assertEqual(len(list(self.directory.iterdir())), 2)

    def test_leaderboard_includes_only_the_public_avatar_reference_and_supports_legacy_rows(self):
        picture = "/api/uploads/profile-pictures/" + ("a" * 32) + ".png"
        self.db.users.records[0]["profile_picture_url"] = picture
        self.db.users.records[0].update({"cramcoins": 100, "level": "Bronze", "streak": 2,
                                         "accuracy": 80.0, "total_questions": 10})
        self.db.users.records[1].update({"cramcoins": 50, "level": "Novice", "streak": 0,
                                         "accuracy": 0.0, "total_questions": 0})
        leaderboard = asyncio.run(UserService(self.db).get_leaderboard())
        self.assertEqual(leaderboard[0].profile_picture_url, picture)
        self.assertIsNone(leaderboard[1].profile_picture_url)
        self.assertFalse(hasattr(leaderboard[0], "email"))

    def test_login_authentication_payload_retains_saved_profile_picture(self):
        from routes.auth import _authentication_response

        picture = "/api/uploads/profile-pictures/" + ("b" * 32) + ".webp"
        user = UserProfile(
            id=self.user_a, email="a@example.com", in_game_name="LearnerA",
            password_hash="hash", profile_picture_url=picture,
        )
        with patch.dict(os.environ, {"JWT_SECRET": "test-only-secret-value-0123456789abcdef"}):
            response = _authentication_response(user, "Login successful")
        self.assertEqual(response["user"]["profile_picture_url"], picture)


if __name__ == "__main__":
    unittest.main()
