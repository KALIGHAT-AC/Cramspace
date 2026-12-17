"""Storage helpers for user profile pictures."""
from __future__ import annotations

import os
import logging
from pathlib import Path
from datetime import datetime
from uuid import uuid4

from fastapi import UploadFile

from services.question_image_service import find_image, store_image

logger = logging.getLogger(__name__)
PROFILE_PICTURE_ROUTE = "/api/uploads/profile-pictures/"


def profile_picture_directory() -> Path:
    configured = os.environ.get("PROFILE_PICTURE_STORAGE_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path(__file__).resolve().parents[1] / "uploads" / "profile_pictures").resolve()


async def store_profile_picture(upload: UploadFile) -> dict:
    return await store_image(
        upload,
        directory=profile_picture_directory(),
        route_prefix="/api/uploads/profile-pictures",
    )


def find_profile_picture(filename: str) -> tuple[Path, str] | None:
    return find_image(filename, profile_picture_directory())


def managed_profile_picture_filename(image_url: str) -> str | None:
    """Return a safe app-managed filename; external/legacy URLs are not files to delete."""
    if not isinstance(image_url, str):
        return None
    # The application stores a same-origin relative path. Do not treat a
    # third-party URL that happens to share this path as an owned local file.
    if not image_url.startswith(PROFILE_PICTURE_ROUTE) or "?" in image_url or "#" in image_url:
        return None
    filename = image_url[len(PROFILE_PICTURE_ROUTE):]
    # A missing file is still a managed reference and can be removed from the
    # durable cleanup queue as already-cleaned; validate its name independently.
    import re
    if not re.fullmatch(r"[0-9a-f]{32}\.(?:jpg|png|webp)", filename):
        return None
    return filename


async def enqueue_profile_picture_cleanup(db, image_url: str | None, deletion_ref: str,
                                         created_at: datetime, session) -> bool:
    """Queue an owned image for post-commit deletion in the caller's transaction."""
    if not managed_profile_picture_filename(image_url):
        return False
    await db["profile_picture_cleanup"].insert_one({
        "_id": str(uuid4()),
        "image_url": image_url,
        "deletion_ref": deletion_ref,
        "created_at": created_at,
    }, session=session)
    return True


async def delete_profile_picture_if_unreferenced(db, image_url: str) -> bool:
    """Delete an app-managed file only when no surviving account references it."""
    filename = managed_profile_picture_filename(image_url)
    if filename is None:
        return True
    if await db.users.find_one({"profile_picture_url": image_url}, {"_id": 1}):
        return True
    image = find_profile_picture(filename)
    if image is None:
        return True
    try:
        image[0].unlink(missing_ok=True)
        return True
    except OSError as error:
        logger.error("Profile-picture cleanup deferred (%s)", type(error).__name__)
        return False


async def drain_profile_picture_cleanup_queue(db) -> None:
    """Retry durable post-commit profile-image cleanup jobs without leaking paths."""
    try:
        jobs = await db["profile_picture_cleanup"].find({}).to_list(length=500)
    except Exception as error:
        logger.error("Profile-picture cleanup queue unavailable (%s)", type(error).__name__)
        return
    for job in jobs:
        try:
            if await delete_profile_picture_if_unreferenced(db, job.get("image_url", "")):
                await db["profile_picture_cleanup"].delete_one({"_id": job["_id"]})
        except Exception as error:
            logger.error("Profile-picture cleanup deferred (%s)", type(error).__name__)
