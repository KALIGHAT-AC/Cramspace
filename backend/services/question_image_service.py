"""Validate, normalize, store, and serve question illustrations."""
from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile, status
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)

MAX_QUESTION_IMAGE_BYTES = 5 * 1024 * 1024
MAX_QUESTION_IMAGE_PIXELS = 40_000_000
CHUNK_SIZE = 64 * 1024
IMAGE_FORMATS = {
    "JPEG": ("jpg", "image/jpeg"),
    "PNG": ("png", "image/png"),
    "WEBP": ("webp", "image/webp"),
}
SAFE_FILENAME_RE = re.compile(r"^[0-9a-f]{32}\.(?:jpg|png|webp)$")


def question_image_directory() -> Path:
    """Return the configured private storage directory, without exposing it."""
    configured = os.environ.get("QUESTION_IMAGE_STORAGE_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path(__file__).resolve().parents[1] / "uploads" / "question_images").resolve()


def _normalize_image(raw: bytes) -> tuple[bytes, str, str]:
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            image_format = probe.format
            if image_format not in IMAGE_FORMATS:
                raise HTTPException(status_code=415, detail="Only JPEG, PNG, and WebP images are supported.")
            if probe.width <= 0 or probe.height <= 0 or probe.width * probe.height > MAX_QUESTION_IMAGE_PIXELS:
                raise HTTPException(status_code=413, detail="Image dimensions exceed the supported limit.")
            if getattr(probe, "n_frames", 1) != 1:
                raise HTTPException(status_code=415, detail="Animated images are not supported.")
            probe.verify()

        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            image = ImageOps.exif_transpose(image)
            extension, media_type = IMAGE_FORMATS[image_format]

            if image_format == "JPEG":
                normalized = image.convert("RGB")
            elif "A" in image.getbands() or "transparency" in image.info:
                normalized = image.convert("RGBA")
            else:
                normalized = image.convert("RGB")

            output = io.BytesIO()
            if image_format == "JPEG":
                normalized.save(output, format="JPEG", quality=90, optimize=True)
            elif image_format == "PNG":
                normalized.save(output, format="PNG", optimize=True)
            else:
                normalized.save(output, format="WEBP", quality=90, method=4)
            cleaned = output.getvalue()
            if len(cleaned) > MAX_QUESTION_IMAGE_BYTES:
                raise HTTPException(status_code=413, detail="The processed image exceeds the 5 MB limit.")
            return cleaned, extension, media_type
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid supported image.") from None


async def store_image(upload: UploadFile, *, directory: Path, route_prefix: str) -> dict:
    """Validate and normalize an image, then store it under a server-generated name."""
    raw_parts: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_QUESTION_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Image uploads are limited to 5 MB.")
        raw_parts.append(chunk)

    if total == 0:
        raise HTTPException(status_code=400, detail="Choose a non-empty image file.")

    normalized, extension, media_type = await asyncio.to_thread(_normalize_image, b"".join(raw_parts))
    directory = directory.resolve()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        filename = f"{uuid.uuid4().hex}.{extension}"
        destination = directory / filename
        with destination.open("xb") as image_file:
            image_file.write(normalized)
    except OSError as error:
        logger.error("Question image storage failed (%s)", type(error).__name__)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The image could not be stored. Please try again.",
        ) from None

    return {
        "image_url": f"{route_prefix.rstrip('/')}/{filename}",
        "media_type": media_type,
    }


async def store_question_image(upload: UploadFile) -> dict:
    """Store a validated question image using the question image directory."""
    return await store_image(
        upload,
        directory=question_image_directory(),
        route_prefix="/api/uploads/question-images",
    )


def find_image(filename: str, directory: Path) -> tuple[Path, str] | None:
    """Resolve only server-generated image names inside the supplied directory."""
    if not SAFE_FILENAME_RE.fullmatch(filename):
        return None

    extension = filename.rsplit(".", 1)[1]
    media_type = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[extension]
    directory = directory.resolve()
    candidate = (directory / filename).resolve()
    if candidate.parent != directory or not candidate.is_file():
        return None
    return candidate, media_type


def find_question_image(filename: str) -> tuple[Path, str] | None:
    """Resolve a question illustration from its dedicated storage directory."""
    return find_image(filename, question_image_directory())
