"""Public delivery for validated profile images; mutations use authenticated routes."""
from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse

from services.profile_picture_service import find_profile_picture

router = APIRouter()


@router.get("/{filename}", include_in_schema=False)
async def get_profile_picture(filename: str):
    resolved = find_profile_picture(filename)
    if not resolved:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile picture not found.")
    path, media_type = resolved
    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )
