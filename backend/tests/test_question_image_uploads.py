"""Isolated tests for protected question-image uploads and safe delivery."""
import io
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from PIL import Image

from routes import developer, question_images
from utils.developer_auth import require_developer


def image_bytes(image_format="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", (3, 2), color=(20, 80, 140)).save(buffer, format=image_format)
    return buffer.getvalue()


class QuestionImageUploadTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp_dir.name)
        app = FastAPI()
        app.include_router(developer.router, prefix="/api/developer")
        app.include_router(question_images.router, prefix="/api/uploads/question-images")

        async def request_developer(request: Request):
            if request.headers.get("authorization") == "Bearer student":
                raise HTTPException(status_code=403, detail="Developer access is required.")
            if request.headers.get("authorization") != "Bearer developer":
                raise HTTPException(status_code=401, detail="Not authenticated")
            return "developer-test-id"

        app.dependency_overrides[require_developer] = request_developer
        self.app = app
        self.storage_patch = patch.dict("os.environ", {"QUESTION_IMAGE_STORAGE_DIR": str(self.directory)})
        self.storage_patch.start()

    def tearDown(self):
        self.storage_patch.stop()
        self.temp_dir.cleanup()

    def request(self, method, path, payload=b"", filename="not-an-image.txt", content_type="text/plain", auth="developer"):
        boundary = f"----question-image-{uuid4().hex}"
        if method == "POST":
            body = (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
                f"Content-Type: {content_type}\r\n\r\n".encode("latin-1")
                + payload
                + f"\r\n--{boundary}--\r\n".encode("latin-1")
            )
            headers = [(b"content-type", f"multipart/form-data; boundary={boundary}".encode()),
                       (b"content-length", str(len(body)).encode())]
        else:
            body = b""
            headers = []
        if auth:
            headers.append((b"authorization", f"Bearer {auth}".encode()))
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method, "scheme": "http", "path": path,
            "raw_path": path.encode(), "query_string": b"", "headers": headers,
            "client": ("127.0.0.1", 12345), "server": ("testserver", 80),
        }
        messages = []
        delivered = False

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
        response_body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
        response_headers = {key.decode().lower(): value.decode() for key, value in start.get("headers", [])}
        try:
            response_json = json.loads(response_body) if response_body else None
        except (ValueError, UnicodeDecodeError):
            response_json = None
        return type("Response", (), {"status_code": start["status"], "headers": response_headers,
                                     "content": response_body, "json": lambda self_: response_json})()

    def upload(self, payload, filename="not-an-image.txt", content_type="text/plain", auth="developer"):
        return self.request("POST", "/api/developer/question-images", payload, filename, content_type, auth)

    def test_authorized_upload_uses_decoded_format_and_safe_server_name(self):
        for source_format, expected_extension, expected_type in (
            ("PNG", "png", "image/png"), ("JPEG", "jpg", "image/jpeg"),
        ):
            with self.subTest(source_format=source_format):
                response = self.upload(image_bytes(source_format), "../../fake.jpg", "image/webp")
                self.assertEqual(response.status_code, 201)
                result = response.json()
                self.assertRegex(
                    result["image_url"],
                    rf"^/api/uploads/question-images/[0-9a-f]{{32}}\.{expected_extension}$",
                )
                self.assertEqual(result["media_type"], expected_type)
                stored = self.directory / result["image_url"].rsplit("/", 1)[1]
                self.assertTrue(stored.is_file())
                with Image.open(stored) as decoded:
                    self.assertEqual(decoded.format, source_format)

    def test_student_and_unauthenticated_uploads_are_denied(self):
        student = self.upload(image_bytes(), auth="student")
        self.assertEqual(student.status_code, 403)

        unauthenticated = self.upload(image_bytes(), auth=None)
        self.assertEqual(unauthenticated.status_code, 401)

    def test_rejects_unsupported_and_invalid_image_content(self):
        unsupported = self.upload(b"<svg></svg>", "image.svg", "image/svg+xml")
        self.assertEqual(unsupported.status_code, 400)
        invalid = self.upload(b"not a png", "image.png", "image/png")
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_rejects_file_larger_than_five_mib(self):
        response = self.upload(b"x" * (5 * 1024 * 1024 + 1))
        self.assertEqual(response.status_code, 413)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_retrieval_serves_only_safe_existing_image_names(self):
        uploaded = self.upload(image_bytes("WEBP"), "photo.bin", "application/octet-stream").json()
        response = self.request("GET", uploaded["image_url"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/webp")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")

        for unsafe in ("..%2Fsecrets", "../secret.jpg", "some-file.jpg", "%2e%2e"):
            self.assertEqual(self.request("GET", f"/api/uploads/question-images/{unsafe}").status_code, 404)

    def test_upload_route_is_protected_by_developer_dependency(self):
        route = next(route for route in developer.router.routes if getattr(route, "path", "") == "/question-images")
        self.assertIn(require_developer, {dependency.call for dependency in route.dependant.dependencies})


if __name__ == "__main__":
    unittest.main()
