"""Fixed download endpoint for the CramSpace mobile app placeholder/release."""
from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse

router = APIRouter()

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MOBILE_APP_DOWNLOAD_DIR = PROJECT_ROOT / "mobile-download"
MOBILE_APP_DOWNLOAD_PATH = MOBILE_APP_DOWNLOAD_DIR / "CramSpace-Mobile-App.txt"
MOBILE_APP_DOWNLOAD_FILENAME = "CramSpace-Mobile-App.txt"
MOBILE_APP_DOWNLOAD_MEDIA_TYPE = "text/plain"


@router.get("/download", name="download_mobile_app")
async def download_mobile_app():
    """Serve only the configured mobile app file as a browser download."""
    if not MOBILE_APP_DOWNLOAD_PATH.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The mobile app download is not currently available.",
        )
    return FileResponse(
        path=MOBILE_APP_DOWNLOAD_PATH,
        media_type=MOBILE_APP_DOWNLOAD_MEDIA_TYPE,
        filename=MOBILE_APP_DOWNLOAD_FILENAME,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
    )
