from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from typing import List
from models.user import UserCreate, UserLogin, UserResponse, LeaderboardEntry, RegistrationOtpVerify, RegistrationOtpResend, RegistrationRecoveryRequest, SelfAccountDeletionRequest
from services.user_service import UserService, get_user_service
from services.registration_service import RegistrationService, get_registration_service
from services.email_service import EmailDeliveryError
from services.profile_picture_service import store_profile_picture
from services.self_account_deletion_service import SelfAccountDeletionService, get_self_account_deletion_service
from services.leaderboard_reward_service import LeaderboardRewardService, get_leaderboard_reward_service
from utils.auth import create_access_token, get_current_user_id, get_deletion_subject, format_time_duration, get_jwt_secret
import logging

router = APIRouter()
logger = logging.getLogger(__name__)

@router.post("/register", response_model=dict, status_code=status.HTTP_202_ACCEPTED)
async def register(
    user_data: UserCreate,
    registration_service: RegistrationService = Depends(get_registration_service)
):
    """Begin registration; no account or authentication token exists yet."""
    get_jwt_secret()
    try:
        return await registration_service.initiate(user_data)
    except HTTPException:
        raise
    except EmailDeliveryError:
        raise HTTPException(status_code=503, detail="Email verification is temporarily unavailable.") from None
    except Exception:
        logger.error("Registration initiation failed due to an internal error")
        raise HTTPException(status_code=500, detail="Registration could not be started.") from None


@router.post("/register/verify", response_model=dict)
async def verify_registration(
    verification: RegistrationOtpVerify,
    registration_service: RegistrationService = Depends(get_registration_service),
):
    """Consume a valid registration OTP, create the user and issue a session."""
    get_jwt_secret()
    try:
        user = await registration_service.verify(str(verification.registration_id), verification.otp)
        return _authentication_response(user, "User created successfully")
    except HTTPException:
        raise
    except Exception:
        logger.error("Registration verification failed due to an internal error")
        raise HTTPException(status_code=500, detail="Registration could not be completed.") from None


@router.post("/register/resend", response_model=dict)
async def resend_registration_otp(
    request: RegistrationOtpResend,
    registration_service: RegistrationService = Depends(get_registration_service),
):
    try:
        return await registration_service.resend(str(request.registration_id))
    except HTTPException:
        raise
    except Exception:
        logger.error("Registration code resend failed due to an internal error")
        raise HTTPException(status_code=500, detail="A verification code could not be sent.") from None


@router.post("/register/recover", response_model=dict)
async def recover_registration(
    request: RegistrationRecoveryRequest,
    registration_service: RegistrationService = Depends(get_registration_service),
):
    """Recover pending UI state only; this endpoint never issues a session."""
    try:
        return await registration_service.recover(str(request.registration_id))
    except Exception:
        logger.error("Registration recovery lookup failed due to an internal error")
        raise HTTPException(status_code=503, detail="Registration status is temporarily unavailable.") from None


def _authentication_response(user, message: str) -> dict:
    access_token = create_access_token(data={"sub": user.id, "email": user.email})
    return {
        "message": message,
        "access_token": access_token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "email": user.email,
            "profile_picture_url": user.profile_picture_url,
            "in_game_name": user.in_game_name,
            "cramcoins": user.cramcoins,
            "level": user.level,
            "streak": user.streak,
            "total_questions": user.total_questions,
            "correct_answers": user.correct_answers,
            "accuracy": user.accuracy,
            "total_time": format_time_duration(user.total_time),
            "achievements": [a.dict() for a in user.achievements],
            "unlocked_chapters": user.unlocked_chapters,
        },
    }

@router.post("/login", response_model=dict)
async def login(
    credentials: UserLogin,
    user_service: UserService = Depends(get_user_service)
):
    """Login user."""
    get_jwt_secret()
    user = await user_service.authenticate_user(credentials.email, credentials.password)
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    return _authentication_response(user, "Login successful")

@router.get("/me", response_model=UserResponse)
async def get_current_user(
    current_user_id: str = Depends(get_current_user_id),
    user_service: UserService = Depends(get_user_service)
):
    """Get current user profile."""
    user = await user_service.get_user_response(current_user_id)
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    return user


@router.delete("/me", response_model=dict)
async def delete_current_account(
    request: SelfAccountDeletionRequest,
    current_user_id: str = Depends(get_deletion_subject),
    deletion_service: SelfAccountDeletionService = Depends(get_self_account_deletion_service),
) -> dict:
    """Delete only the account authenticated by the validated bearer token."""
    return await deletion_service.delete_current_user(current_user_id, request)


@router.post("/me/profile-picture", response_model=dict)
async def upload_current_profile_picture(
    file: UploadFile = File(...),
    current_user_id: str = Depends(get_current_user_id),
    user_service: UserService = Depends(get_user_service),
):
    stored = await store_profile_picture(file)
    if not await user_service.set_profile_picture(current_user_id, stored["image_url"]):
        raise HTTPException(status_code=404, detail="User not found.")
    return {"profile_picture_url": stored["image_url"]}


@router.delete("/me/profile-picture", response_model=dict)
async def remove_current_profile_picture(
    current_user_id: str = Depends(get_current_user_id),
    user_service: UserService = Depends(get_user_service),
):
    if not await user_service.remove_profile_picture(current_user_id):
        raise HTTPException(status_code=404, detail="User not found.")
    return {"profile_picture_url": None}

@router.get("/leaderboard", response_model=List[LeaderboardEntry])
async def get_leaderboard(
    limit: int = 50,
    skip: int = 0,
    user_service: UserService = Depends(get_user_service)
):
    """Get global leaderboard."""
    return await user_service.get_leaderboard(limit=limit, skip=skip)

@router.get("/rank/{user_id}", response_model=dict)
async def get_user_rank(
    user_id: str,
    user_service: UserService = Depends(get_user_service)
):
    """Get user's current rank."""
    rank = await user_service.get_user_rank(user_id)
    
    if rank is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    
    return {"rank": rank}


@router.get("/me/leaderboard-rewards", response_model=dict)
async def list_my_leaderboard_rewards(
    limit: int = Query(default=50, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    current_user_id: str = Depends(get_current_user_id),
    reward_service: LeaderboardRewardService = Depends(get_leaderboard_reward_service),
) -> dict:
    return await reward_service.list_my_rewards(current_user_id, limit, skip)

@router.get("/me/leaderboard-rewards/{reward_id}", response_model=dict)
async def get_my_leaderboard_reward(
    reward_id: str,
    current_user_id: str = Depends(get_current_user_id),
    reward_service: LeaderboardRewardService = Depends(get_leaderboard_reward_service),
):
    return await reward_service.get_my_reward(current_user_id, reward_id)

@router.patch("/me/leaderboard-rewards/{reward_id}/read", response_model=dict)
async def mark_my_leaderboard_reward_read(
    reward_id: str,
    current_user_id: str = Depends(get_current_user_id),
    reward_service: LeaderboardRewardService = Depends(get_leaderboard_reward_service),
):
    return await reward_service.mark_my_reward_read(current_user_id, reward_id)


@router.post("/me/leaderboard-rewards/{reward_id}/claim", response_model=dict)
async def claim_my_leaderboard_reward(
    reward_id: str,
    current_user_id: str = Depends(get_current_user_id),
    reward_service: LeaderboardRewardService = Depends(get_leaderboard_reward_service),
) -> dict:
    return await reward_service.claim(current_user_id, reward_id)

@router.get("/leaderboards/{period_type}", response_model=dict)
async def get_historical_period_leaderboard(
    period_type: str,
    limit: int = Query(default=50, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    current_user_id: str = Depends(get_current_user_id),
    reward_service: LeaderboardRewardService = Depends(get_leaderboard_reward_service),
):
    return await reward_service.list_period_leaderboard(current_user_id, period_type, limit, skip)

@router.post("/achievement/{achievement_id}", response_model=dict)
async def unlock_achievement(
    achievement_id: str,
    current_user_id: str = Depends(get_current_user_id),
    user_service: UserService = Depends(get_user_service)
):
    """Unlock an achievement for the current user."""
    success = await user_service.unlock_achievement(current_user_id, achievement_id)
    
    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Achievement could not be unlocked"
        )
    
    return {"message": "Achievement unlocked successfully"}
