"""Narrow developer-only authorization built on the existing bearer JWT."""
import logging
import os
from uuid import UUID

from fastapi import Depends, HTTPException, status

from services.user_service import UserService, get_user_service
from utils.auth import get_current_user_id

logger = logging.getLogger(__name__)
DEVELOPER_IDS_ENV = "DEVELOPER_USER_IDS"


def get_developer_user_ids() -> frozenset[str]:
    """Read and validate the server-side comma-separated UUID allowlist."""
    configured = os.environ.get(DEVELOPER_IDS_ENV)
    if configured is None or not configured.strip():
        logger.warning("Developer access is disabled because its allowlist is not configured")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Developer access is unavailable due to server configuration.",
        )

    entries = configured.split(",")
    if any(not entry.strip() for entry in entries):
        logger.warning("Developer access is disabled because its allowlist is malformed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Developer access is unavailable due to server configuration.",
        )

    try:
        parsed = [str(UUID(entry.strip())) for entry in entries]
    except (ValueError, AttributeError):
        logger.warning("Developer access is disabled because its allowlist is malformed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Developer access is unavailable due to server configuration.",
        ) from None

    if len(parsed) != len(set(parsed)):
        logger.warning("Developer access is disabled because its allowlist contains duplicates")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Developer access is unavailable due to server configuration.",
        )
    return frozenset(parsed)


async def require_developer(
    current_user_id: str = Depends(get_current_user_id),
    user_service: UserService = Depends(get_user_service),
) -> str:
    """Require a valid JWT subject that is allowlisted and still active."""
    allowed_ids = get_developer_user_ids()
    try:
        normalized_user_id = str(UUID(current_user_id))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Developer access is required.",
        ) from None

    if normalized_user_id not in allowed_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Developer access is required.",
        )

    try:
        active_user = await user_service.get_user_by_id(normalized_user_id)
    except Exception:
        logger.error("Developer identity could not be verified")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Developer access could not be verified.",
        ) from None

    if active_user is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Developer access is required.",
        )
    return normalized_user_id
