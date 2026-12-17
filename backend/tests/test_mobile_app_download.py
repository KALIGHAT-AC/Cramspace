import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from routes import mobile_app


class MobileAppDownloadTests(unittest.TestCase):
    def test_download_serves_only_the_configured_placeholder_with_attachment_headers(self):
        response = asyncio.run(mobile_app.download_mobile_app())
        self.assertEqual(Path(response.path), mobile_app.MOBILE_APP_DOWNLOAD_PATH)
        self.assertIn("attachment", response.headers["content-disposition"])
        self.assertIn(mobile_app.MOBILE_APP_DOWNLOAD_FILENAME, response.headers["content-disposition"])
        self.assertEqual(response.headers["content-type"], "text/plain; charset=utf-8")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertIn(b"will be available soon", Path(response.path).read_bytes())

    def test_missing_configured_download_returns_404(self):
        with tempfile.TemporaryDirectory() as directory:
            missing_path = Path(directory) / "not-present.txt"
            with patch.object(mobile_app, "MOBILE_APP_DOWNLOAD_PATH", missing_path):
                with self.assertRaises(HTTPException) as raised:
                    asyncio.run(mobile_app.download_mobile_app())

        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(raised.exception.detail, "The mobile app download is not currently available.")

    def test_route_has_no_client_controlled_path_parameter(self):
        route = next(route for route in mobile_app.router.routes if route.name == "download_mobile_app")
        self.assertEqual(route.path, "/download")
        self.assertEqual(route.methods, {"GET"})
        self.assertEqual(route.dependant.path_params, [])


if __name__ == "__main__":
    unittest.main()
