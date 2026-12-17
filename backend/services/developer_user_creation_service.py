"""Transactional developer provisioning built on the normal registration service."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import uuid

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from database.db import get_database
from models.developer import DeveloperUserCreateRequest
from models.user import UserCreate
from services.user_service import UserService
from utils.auth import get_jwt_secret

logger = logging.getLogger(__name__)
AUDIT_COLLECTION = "developer_user_creation_audit"


class DeveloperUserCreationService:
    def __init__(self, db):
        self.db = db
        self.users = db.users
        self.audit = db[AUDIT_COLLECTION]
        self.registration = UserService(db)

    @staticmethod
    def _response(user: dict, idempotency_key: str) -> dict:
        return {
            "id": user["id"],
            "username": user["in_game_name"],
            "email": user["email"],
            "email_verified": bool(user.get("email_verified", False)),
            "is_active": bool(user.get("is_active", True)),
            "cramcoins": user.get("cramcoins", 0),
            "level": user.get("level", "Novice"),
            "level_progression_points": user.get("level_progression_points", 0),
            "created_at": user.get("created_at") or user.get("join_date"),
            "creation_source": "developer_dashboard",
            "idempotency_key": idempotency_key,
            "outcome": "created",
        }

    async def _replay(self, record: dict, key: str, session=None) -> dict:
        user = await self.users.find_one({"id": record["created_user_id"]}, session=session)
        if not user:
            raise HTTPException(status_code=410, detail="The account created by this request no longer exists.")
        return self._response(user, key)

    @staticmethod
    def _request_fingerprint(developer_id: str, request: DeveloperUserCreateRequest) -> str:
        # Keyed digest prevents the audit row from becoming an offline password
        # verifier if it is exposed. The signing secret itself is never stored.
        canonical = json.dumps({
            "developer_user_id": developer_id,
            "username": request.username,
            "email": str(request.email) if request.email is not None else None,
            "password": request.password,
        }, sort_keys=True, separators=(",", ":"))
        return hmac.new(get_jwt_secret().encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()

    async def create_user(self, developer_id: str, request: DeveloperUserCreateRequest) -> dict:
        key = str(request.idempotency_key)
        query = {"developer_user_id": developer_id, "idempotency_key": key}
        fingerprint = self._request_fingerprint(developer_id, request)
        email = str(request.email) if request.email is not None else (
            f"provisioned+{hashlib.sha256(f'{developer_id}:{key}'.encode()).hexdigest()[:24]}@example.com"
        )

        async def transaction_body(session):
            previous = await self.audit.find_one(query, session=session)
            if previous:
                if not hmac.compare_digest(previous.get("request_fingerprint", ""), fingerprint):
                    raise HTTPException(status_code=409, detail="Idempotency key was already used for a different account request.")
                user = await self.users.find_one({"id": previous["created_user_id"]}, session=session)
                if not user:
                    raise HTTPException(status_code=410, detail="The account created by this request no longer exists.")
                return self._response(user, key)

            user_data = UserCreate(
                email=email,
                in_game_name=request.username,
                password=request.password,
            )
            profile = await self.registration.create_user(
                user_data,
                session=session,
                email_verified=False,
            )
            now = datetime.now(timezone.utc)
            record_id = str(uuid.uuid4())
            audit_record = {
                "_id": record_id,
                "record_id": record_id,
                "developer_user_id": developer_id,
                "created_user_id": profile.id,
                "username": profile.in_game_name,
                "created_at": now,
                "creation_source": "developer_dashboard",
                "email_verified": False,
                "idempotency_key": key,
                "request_fingerprint": fingerprint,
                "outcome": "created",
            }
            await self.audit.insert_one(audit_record, session=session)
            return self._response(profile.model_dump(), key)

        try:
            client = getattr(self.db, "client", None)
            if client is None:
                raise RuntimeError("Transactional database client is unavailable")
            session = await client.start_session()
            async with session:
                return await session.with_transaction(transaction_body)
        except HTTPException:
            raise
        except DuplicateKeyError:
            return await self._reconcile(query, key, fingerprint, duplicate_user_conflict=True)
        except Exception as error:
            logger.error("Developer user creation transaction failed (%s)", type(error).__name__)
            return await self._reconcile(query, key, fingerprint)

    async def _reconcile(self, query: dict, key: str, fingerprint: str, duplicate_user_conflict: bool = False) -> dict:
        try:
            record = await self.audit.find_one(query)
        except Exception:
            logger.error("Developer user creation outcome could not be reconciled")
            raise HTTPException(
                status_code=503,
                detail="Account creation outcome is unconfirmed. Retry only with the same idempotency key.",
            ) from None
        if record:
            if not hmac.compare_digest(record.get("request_fingerprint", ""), fingerprint):
                raise HTTPException(status_code=409, detail="Idempotency key was already used for a different account request.")
            return await self._replay(record, key)
        if duplicate_user_conflict:
            raise HTTPException(status_code=409, detail="Email address or username is already registered.") from None
        raise HTTPException(
            status_code=503,
            detail="Account creation outcome is unconfirmed. Retry only with the same idempotency key.",
        ) from None


async def get_developer_user_creation_service() -> DeveloperUserCreationService:
    return DeveloperUserCreationService(await get_database())
