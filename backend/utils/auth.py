from passlib.context import CryptContext
from jose import JWTError, jwt
from datetime import datetime, timedelta
from fastapi import HTTPException, status, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import os
import logging
from typing import Optional
from uuid import UUID

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

JWT_SECRET_MIN_LENGTH = 32
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 7 days

security = HTTPBearer()
logger = logging.getLogger(__name__)


def get_jwt_secret() -> str:
    """Return the configured signing secret or fail without exposing it."""
    secret = os.environ.get("JWT_SECRET", "").strip()
    if len(secret) < JWT_SECRET_MIN_LENGTH or len(set(secret)) < 16:
        raise RuntimeError(
            "JWT_SECRET must be configured with a high-entropy value of at least "
            f"{JWT_SECRET_MIN_LENGTH} characters and 16 distinct characters. "
            "Generate it once and keep it stable "
            "across application restarts."
        )
    return secret

def hash_password(password: str) -> str:
    """Hash a password for storing."""
    return pwd_context.hash(password)

def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a stored password against one provided by user."""
    return pwd_context.verify(plain_password, hashed_password)

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    """Create JWT access token."""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, get_jwt_secret(), algorithm=ALGORITHM)
    return encoded_jwt

def verify_token(token: str):
    """Verify JWT token and return payload."""
    try:
        payload = jwt.decode(token, get_jwt_secret(), algorithms=[ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Could not validate credentials",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return payload
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

async def get_current_user_id(credentials: HTTPAuthorizationCredentials = Depends(security)):
    """Get the JWT subject only while its account still exists and is active."""
    token = credentials.credentials
    payload = verify_token(token)
    user_id = payload.get("sub")
    # JWTs are otherwise valid until expiry. Consult account state so deleting
    # an account immediately invalidates already-issued bearer tokens too.
    try:
        from database.db import get_database
        database = await get_database()
        account = await database.users.find_one(
            {"id": user_id, "is_active": {"$ne": False}}, {"_id": 1}
        )
    except Exception:
        logger.error("Authenticated account state could not be verified")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Account authentication could not be verified.",
        ) from None
    if not account:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user_id


async def get_deletion_subject(credentials: HTTPAuthorizationCredentials = Depends(security)):
    """Validate a bearer JWT for deletion replay without requiring a live user row.

    This dependency is reserved for the self-deletion endpoint. Every other
    authenticated route must continue using ``get_current_user_id`` so deleted
    accounts cannot use their otherwise-unexpired JWTs.
    """
    payload = verify_token(credentials.credentials)
    user_id = payload.get("sub")
    try:
        return str(UUID(user_id))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

def format_time_duration(minutes: int) -> str:
    """Format minutes into human readable duration."""
    if minutes < 60:
        return f"{minutes}m"
    
    hours = minutes // 60
    remaining_minutes = minutes % 60
    
    if hours < 24:
        return f"{hours}h {remaining_minutes}m"
    
    days = hours // 24
    remaining_hours = hours % 24
    return f"{days}d {remaining_hours}h {remaining_minutes}m"

def calculate_level(cramcoins: int) -> str:
    """Calculate user level based on cramcoins."""
    if cramcoins < 1000:
        return "Novice"
    elif cramcoins < 2500:
        return "Bronze"
    elif cramcoins < 5000:
        return "Silver"
    elif cramcoins < 10000:
        return "Gold"
    elif cramcoins < 20000:
        return "Platinum"
    else:
        return "Diamond"

def calculate_coins_for_next_level(current_coins: int) -> int:
    """Calculate coins needed for next level."""
    levels = [1000, 2500, 5000, 10000, 20000]
    for level_threshold in levels:
        if current_coins < level_threshold:
            return level_threshold - current_coins
    return 0  # Already at max level
