from fastapi import APIRouter, Depends, HTTPException, status
from services.data_service import DataService, get_data_service

router = APIRouter()


def require_admin_configuration() -> None:
    """Fail closed until Cramspace defines a trusted administrator identity."""
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=(
            "Administrative operations are disabled until an administrator "
            "authorization mechanism is configured."
        ),
    )


@router.post("/initialize-sample-data", response_model=dict)
async def initialize_sample_data(
    _: None = Depends(require_admin_configuration),
    data_service: DataService = Depends(get_data_service),
):
    """Initialize database with sample data (version-aware, safe for users)."""
    success = await data_service.initialize_sample_data()
    return {
        "success": success,
        "message": "Sample data initialized successfully"
        if success
        else "Failed to initialize sample data",
    }


@router.post("/refresh-content", response_model=dict)
async def refresh_content(
    _: None = Depends(require_admin_configuration),
    data_service: DataService = Depends(get_data_service),
):
    """Force-refresh all content (subjects, chapters, questions).
    User data (accounts, progress, balances, achievements) is NEVER touched."""
    success = await data_service.force_refresh_content()
    return {
        "success": success,
        "message": "Content refreshed successfully"
        if success
        else "Failed to refresh content",
    }
