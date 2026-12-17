from fastapi import FastAPI, APIRouter, Request
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
import os
import logging
from pathlib import Path
import sys
import asyncio

backend_dir = Path(__file__).parent
sys.path.append(str(backend_dir))

from database.db import connect_to_mongo, close_mongo_connection
from routes import auth, quiz, admin, developer, question_images, profile_pictures, mobile_app
from utils.auth import get_jwt_secret

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

DEFAULT_FRONTEND_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
)


def get_allowed_origins() -> list[str]:
    """Return explicit browser origins from config or local-development defaults."""
    configured = os.environ.get("FRONTEND_ORIGINS")
    if configured is None:
        return list(DEFAULT_FRONTEND_ORIGINS)

    origins = sorted({origin.strip().rstrip("/") for origin in configured.split(",") if origin.strip()})
    if "*" in origins:
        raise ValueError("FRONTEND_ORIGINS must contain explicit origins; wildcard is not allowed.")
    return origins

app = FastAPI(title="Cramspace API", version="1.0.0")


@app.exception_handler(RequestValidationError)
async def redact_developer_account_creation_validation(request: Request, exc: RequestValidationError):
    """Avoid echoing submitted secrets in registration/provisioning validation errors."""
    if request.method == "POST" and (
        request.url.path.startswith("/api/auth/")
        or request.url.path == "/api/developer/users"
    ):
        safe_errors = [
            {key: error[key] for key in ("loc", "msg", "type") if key in error}
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": jsonable_encoder(safe_errors)})
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(exc.errors())})

api_router = APIRouter(prefix="/api")

api_router.include_router(auth.router, prefix="/auth", tags=["authentication"])
api_router.include_router(quiz.router, prefix="/quiz", tags=["quiz"])
api_router.include_router(admin.router, prefix="/admin", tags=["admin"])
api_router.include_router(developer.router, prefix="/developer", tags=["developer"])
api_router.include_router(question_images.router, prefix="/uploads/question-images", tags=["question images"])
api_router.include_router(profile_pictures.router, prefix="/uploads/profile-pictures", tags=["profile pictures"])
api_router.include_router(mobile_app.router, prefix="/mobile-app", tags=["mobile app download"])

@api_router.get("/")
async def root():
    return {"message": "Cramspace API is running!", "status": "healthy"}

@api_router.get("/health")
async def health_check():
    return {"status": "healthy", "service": "cramspace-api"}

app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=get_allowed_origins(),
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)
_leaderboard_reward_stop: asyncio.Event | None = None
_leaderboard_reward_task: asyncio.Task | None = None

@app.on_event("startup")
async def startup_event():
    """Initialize database connection and sample data on startup."""
    # Authentication must never start with a fallback or per-process secret.
    get_jwt_secret()
    try:
        await connect_to_mongo()
        logger.info("Database connected successfully")

        # Retry durable profile-picture cleanup jobs left after a committed
        # account deletion whose filesystem cleanup previously failed.
        from database.db import get_database
        from services.profile_picture_service import drain_profile_picture_cleanup_queue
        await drain_profile_picture_cleanup_queue(await get_database())
        
        from services.data_service import get_data_service
        data_service = await get_data_service()
        initialized = await data_service.initialize_sample_data()
        if not initialized:
            raise RuntimeError("Sample content initialization did not complete")
        logger.info("Sample data initialization completed")

        # The worker remains idle until the baseline activation marker is
        # active. Afterward it can process delayed periods from the historical
        # balance log; incomplete coverage never falls back to current balances.
        global _leaderboard_reward_stop, _leaderboard_reward_task
        from services.leaderboard_reward_service import reward_worker
        from services.leaderboard_reward_service import reward_timezone
        reward_timezone()  # Reject an invalid configured IANA timezone at startup.
        if _leaderboard_reward_task is None or _leaderboard_reward_task.done():
            _leaderboard_reward_stop = asyncio.Event()
            _leaderboard_reward_task = asyncio.create_task(
                reward_worker(_leaderboard_reward_stop), name="leaderboard-reward-worker"
            )
        
    except Exception:
        logger.error("Backend startup failed while connecting to MongoDB or initializing content")
        raise RuntimeError("Backend startup failed while connecting to MongoDB or initializing content") from None

@app.on_event("shutdown")
async def shutdown_event():
    """Close database connection on shutdown."""
    global _leaderboard_reward_stop, _leaderboard_reward_task
    if _leaderboard_reward_stop is not None:
        _leaderboard_reward_stop.set()
    if _leaderboard_reward_task is not None:
        try:
            await asyncio.wait_for(_leaderboard_reward_task, timeout=5)
        except asyncio.TimeoutError:
            _leaderboard_reward_task.cancel()
            await asyncio.gather(_leaderboard_reward_task, return_exceptions=True)
    _leaderboard_reward_stop = None
    _leaderboard_reward_task = None
    await close_mongo_connection()
    logger.info("Database connection closed")
