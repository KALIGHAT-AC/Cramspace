"""Transactional developer level assignments with progression baselines."""
from datetime import datetime, timezone
import logging
import uuid

from fastapi import HTTPException, status
from pymongo.errors import DuplicateKeyError

from database.db import get_database
from models.developer import DeveloperLevelAdjustmentRequest
from utils.developer_auth import get_developer_user_ids
from utils.progression import LEVELS

logger = logging.getLogger(__name__)
LEVEL_ADJUSTMENT_COLLECTION = "developer_level_adjustments"


class DeveloperLevelService:
    def __init__(self, db):
        self.db = db
        self.users = db.users
        self.ledger = db[LEVEL_ADJUSTMENT_COLLECTION]

    @staticmethod
    def _public(record: dict) -> dict:
        return {key: record[key] for key in (
            "adjustment_id", "idempotency_key", "developer_user_id", "target_user_id",
            "previous_level", "new_level", "level_progression_points", "reason",
            "created_at", "outcome",
        )}

    @classmethod
    def _replay(cls, record: dict, developer_id: str, target_id: str, request) -> dict:
        same = all((
            record.get("developer_user_id") == developer_id,
            record.get("target_user_id") == target_id,
            record.get("new_level") == request.target_level,
            record.get("reason") == request.reason,
        ))
        if not same:
            raise HTTPException(status_code=409, detail="Idempotency key was already used for a different level adjustment.")
        return cls._public(record)

    async def adjust_level(self, developer_id: str, target_id: str, request: DeveloperLevelAdjustmentRequest) -> dict:
        if request.target_level not in LEVELS:
            raise HTTPException(status_code=422, detail="Unsupported target level.")
        try:
            developer_ids = get_developer_user_ids()
        except HTTPException:
            raise
        if target_id == developer_id or target_id in developer_ids:
            raise HTTPException(status_code=409, detail="Developer accounts cannot be changed through student level management.")

        request_key = str(request.idempotency_key)
        key_query = {"developer_user_id": developer_id, "idempotency_key": request_key}
        record_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc)

        async def apply(session):
            existing = await self.ledger.find_one(key_query, session=session)
            if existing:
                return self._replay(existing, developer_id, target_id, request)

            user = await self.users.find_one({"id": target_id, "is_active": True}, session=session)
            if not user:
                raise HTTPException(status_code=404, detail="Active target user not found.")
            progression_points = user.get("level_progression_points", 0)
            if (not isinstance(progression_points, int) or isinstance(progression_points, bool)
                    or progression_points < 0):
                logger.error("Developer level assignment found invalid stored progression points")
                raise HTTPException(status_code=503, detail="Target progression could not be safely updated.")
            previous_level = user.get("level", "Novice")
            if previous_level not in LEVELS:
                previous_level = "Novice"
            outcome = "applied" if previous_level != request.target_level else "no_change"
            record = {
                "_id": record_id,
                "adjustment_id": record_id,
                "idempotency_key": request_key,
                "developer_user_id": developer_id,
                "target_user_id": target_id,
                "previous_level": previous_level,
                "new_level": request.target_level,
                "level_progression_points": progression_points,
                "reason": request.reason,
                "created_at": created_at,
                "outcome": outcome,
                "operation": "developer_level_adjustment",
            }
            await self.ledger.insert_one(record, session=session)
            if outcome == "applied":
                result = await self.users.update_one(
                    {"_id": user["_id"], "id": target_id, "is_active": True,
                     "level": user["level"] if "level" in user else {"$exists": False},
                     "level_progression_points": (
                         user["level_progression_points"]
                         if "level_progression_points" in user else {"$exists": False}
                     )},
                    {"$set": {
                        "level": request.target_level,
                        "level_progression_points": progression_points,
                        "level_baseline": request.target_level,
                        "level_baseline_points": progression_points,
                        "updated_at": created_at,
                    }},
                    session=session,
                )
                if getattr(result, "matched_count", 0) != 1:
                    raise HTTPException(status_code=409, detail="Target level changed concurrently; retry with the same idempotency key.")
            return self._public(record)

        try:
            client = getattr(self.db, "client", None)
            if client is None:
                raise RuntimeError("MongoDB transaction client is unavailable")
            session = await client.start_session()
            async with session:
                return await session.with_transaction(apply)
        except HTTPException:
            raise
        except DuplicateKeyError:
            return await self._reconcile(key_query, developer_id, target_id, request)
        except Exception as error:
            logger.error("Developer level transaction failed (%s)", type(error).__name__)
            return await self._reconcile(key_query, developer_id, target_id, request)

    async def _reconcile(self, key_query: dict, developer_id: str, target_id: str, request) -> dict:
        try:
            record = await self.ledger.find_one(key_query)
        except Exception:
            logger.error("Developer level outcome could not be reconciled")
            raise HTTPException(status_code=503, detail="Level adjustment outcome is unconfirmed. Retry only with the same idempotency key.") from None
        if record:
            return self._replay(record, developer_id, target_id, request)
        raise HTTPException(status_code=503, detail="Level adjustment outcome is unconfirmed. Retry only with the same idempotency key.") from None


async def get_developer_level_service() -> DeveloperLevelService:
    return DeveloperLevelService(await get_database())
