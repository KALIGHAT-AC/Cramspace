"""Audited, idempotent developer-only Cramcoin adjustments."""
from datetime import datetime, timezone
import logging
import uuid

from fastapi import HTTPException, status
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from database.db import get_database
from models.developer import CramcoinAdjustmentRequest
from services.balance_history_service import BalanceHistoryService

logger = logging.getLogger(__name__)
ADJUSTMENT_COLLECTION = "developer_cramcoin_adjustments"


class DeveloperService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.users_collection = db.users
        self.adjustments_collection = db[ADJUSTMENT_COLLECTION]

    @staticmethod
    def _matches_payload(record: dict, developer_user_id: str, target_user_id: str,
                         request: CramcoinAdjustmentRequest) -> bool:
        return all((
            record.get("developer_user_id") == developer_user_id,
            record.get("target_user_id") == target_user_id,
            record.get("operation") == request.operation,
            record.get("requested_amount") == request.amount,
            record.get("reason") == request.reason,
        ))

    @staticmethod
    def _public_record(record: dict) -> dict:
        return {
            "adjustment_id": record["adjustment_id"],
            "idempotency_key": record["idempotency_key"],
            "developer_user_id": record["developer_user_id"],
            "target_user_id": record["target_user_id"],
            "operation": record["operation"],
            "requested_amount": record["requested_amount"],
            "previous_balance": record["previous_balance"],
            "new_balance": record["new_balance"],
            "actual_change": record["actual_change"],
            "reason": record["reason"],
            "created_at": record["created_at"],
        }

    def _existing_result(self, record: dict, developer_user_id: str,
                         target_user_id: str, request: CramcoinAdjustmentRequest) -> dict:
        if not self._matches_payload(record, developer_user_id, target_user_id, request):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency key was already used for a different adjustment.",
            )
        return self._public_record(record)

    async def adjust_cramcoins(
        self,
        developer_user_id: str,
        target_user_id: str,
        request: CramcoinAdjustmentRequest,
    ) -> dict:
        """Commit the user balance and append-only ledger record in one transaction."""
        key_query = {
            "developer_user_id": developer_user_id,
            "idempotency_key": request.idempotency_key,
        }
        adjustment_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc)

        async def apply_in_transaction(session):
            existing = await self.adjustments_collection.find_one(key_query, session=session)
            if existing:
                return self._existing_result(existing, developer_user_id, target_user_id, request)

            user = await self.users_collection.find_one(
                {"id": target_user_id, "is_active": True}, session=session
            )
            if not user:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target user not found.")

            previous = user.get("cramcoins", 0)
            if not isinstance(previous, int) or isinstance(previous, bool) or previous < 0:
                logger.error("Developer adjustment found an invalid stored balance")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Target balance could not be safely adjusted.",
                )

            if request.operation == "add":
                updated = previous + request.amount
            elif request.operation == "deduct":
                if request.amount > previous:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Deduction exceeds the target user's current balance.",
                    )
                updated = previous - request.amount
            else:
                updated = request.amount

            if updated > 9_223_372_036_854_775_807:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Resulting balance exceeds the supported integer range.",
                )

            record = {
                "_id": adjustment_id,
                "adjustment_id": adjustment_id,
                "idempotency_key": request.idempotency_key,
                "developer_user_id": developer_user_id,
                "target_user_id": target_user_id,
                "operation": request.operation,
                "requested_amount": request.amount,
                "previous_balance": previous,
                "new_balance": updated,
                "actual_change": updated - previous,
                "reason": request.reason,
                "created_at": created_at,
                "source": "developer_adjustment",
            }

            await self.adjustments_collection.insert_one(record, session=session)
            await BalanceHistoryService(self.db).apply_balance_change(
                session=session,
                user_id=target_user_id,
                event_id=f"developer:{developer_user_id}:{request.idempotency_key}",
                event_type="developer_adjustment",
                source_id=adjustment_id,
                new_balance=updated,
                extra_update={"$set": {"updated_at": created_at}},
            )
            return self._public_record(record)

        try:
            client = self.db.client
            if client is None:
                raise RuntimeError("MongoDB transaction client is unavailable")
            session = await client.start_session()
            async with session:
                result = await session.with_transaction(apply_in_transaction)
            return result
        except HTTPException:
            raise
        except DuplicateKeyError:
            return await self._reconcile_request(key_query, developer_user_id, target_user_id, request)
        except Exception as error:
            # This read handles an ambiguous commit acknowledgment. It never
            # retries the balance write; clients must retry only with this key.
            logger.error("Developer adjustment transaction failed (%s)", type(error).__name__)
            return await self._reconcile_request(key_query, developer_user_id, target_user_id, request)

    async def _reconcile_request(self, key_query: dict, developer_user_id: str,
                                 target_user_id: str, request: CramcoinAdjustmentRequest) -> dict:
        try:
            record = await self.adjustments_collection.find_one(key_query)
        except Exception:
            logger.error("Developer adjustment outcome could not be reconciled")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Adjustment outcome could not be confirmed. Retry with the same idempotency key.",
            ) from None
        if record:
            return self._existing_result(record, developer_user_id, target_user_id, request)
        logger.error("Developer adjustment transaction failed or could not be confirmed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Atomic adjustment could not be confirmed. Retry with the same idempotency key.",
        ) from None

    async def get_adjustment_history(self, target_user_id: str, limit: int = 50, skip: int = 0) -> dict:
        user = await self.users_collection.find_one(
            {"id": target_user_id, "is_active": True}, {"_id": 1}
        )
        if not user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target user not found.")

        cursor = self.adjustments_collection.find({"target_user_id": target_user_id})
        cursor = cursor.sort("created_at", -1).skip(skip).limit(limit)
        records = await cursor.to_list(length=limit)
        return {
            "items": [self._public_record(record) for record in records],
            "limit": limit,
            "skip": skip,
        }


async def get_developer_service() -> DeveloperService:
    db = await get_database()
    return DeveloperService(db)
