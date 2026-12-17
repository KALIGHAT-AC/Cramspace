"""Public read-only delivery for validated question illustrations."""
from fastapi import APIRouter, HTTPException, status
from fastapi.responses import FileResponse

from services.question_image_service import find_question_image

router = APIRouter()


@router.get("/{filename}", include_in_schema=False)
async def get_question_image(filename: str):
    resolved = find_question_image(filename)
    if not resolved:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Question image not found.")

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
