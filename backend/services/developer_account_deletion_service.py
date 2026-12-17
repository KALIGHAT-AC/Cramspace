"""Transactional, idempotent deletion of one student account and its personal data."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import logging
import uuid
from uuid import UUID

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from utils.developer_auth import get_developer_user_ids
from services.profile_picture_service import enqueue_profile_picture_cleanup, drain_profile_picture_cleanup_queue

logger = logging.getLogger(__name__)
DELETION_LEDGER = "developer_account_deletions"
PERSONAL_COLLECTIONS = ("user_stats", "daily_quests", "quiz_attempts")
RETAINED_USER_REFERENCES = (
    ("quest_reward_ledger", "user_id"),
    ("leaderboard_rewards", "user_id"),
    ("developer_cramcoin_adjustments", "target_user_id"),
    ("developer_chapter_access_ledger", "target_user_id"),
    ("developer_level_adjustments", "target_user_id"),
    ("developer_user_creation_audit", "created_user_id"),
)


def _replace_identifier(value, identifier: str, replacement: str):
    if isinstance(value, str):
        return value.replace(identifier, replacement)
    if isinstance(value, list):
        return [_replace_identifier(item, identifier, replacement) for item in value]
    if isinstance(value, dict):
        return {key: _replace_identifier(item, identifier, replacement) for key, item in value.items()}
    return value


class DeveloperAccountDeletionService:
    def __init__(self, db):
        self.db = db
        self.users = db.users
        self.ledger = db[DELETION_LEDGER]

    @staticmethod
    def _normalize_user_id(user_id: str) -> str:
        try:
            return str(UUID(user_id))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(status_code=422, detail="User ID must be a valid UUID.") from None

    @staticmethod
    def _request_fingerprint(user_id: str, reason: str) -> str:
        canonical = json.dumps({"user_id": user_id, "reason": reason}, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def _replay(record: dict, fingerprint: str) -> dict:
        if record.get("request_fingerprint") != fingerprint:
            raise HTTPException(status_code=409, detail="Idempotency key was already used for a different deletion request.")
        return record["response"]

    async def _anonymize_reward_rows(self, user_id: str, tombstone: str, session) -> None:
        collection = self.db["quest_reward_ledger"]
        rows = await collection.find({"user_id": user_id}, session=session).to_list(length=None)
        for row in rows:
            old_id = row.get("_id")
            sanitized = _replace_identifier(deepcopy(row), user_id, tombstone)
            sanitized["_id"] = str(uuid.uuid4())
            sanitized["user_id"] = tombstone
            sanitized["account_deleted"] = True
            await collection.insert_one(sanitized, session=session)
            removed = await collection.delete_one({"_id": old_id, "user_id": user_id}, session=session)
            if getattr(removed, "deleted_count", 0) != 1:
                raise RuntimeError("Reward history changed during account anonymization")

    async def _anonymize_retained_ledgers(self, user_id: str, tombstone: str, session,
                                          last_balance_revision: int = 0) -> None:
        from services.balance_history_service import BalanceHistoryService, event_key

        balance_history = BalanceHistoryService(self.db)
        tracking = await balance_history.meta.find_one({"_id": "spendable-balance-v1", "status": "active"}, session=session)
        if tracking:
            await balance_history.record_population_change(
                session=session,
                user_id=user_id,
                event_id=event_key(user_id, "account_deleted", tombstone),
                is_active=False,
                source_id=tombstone,
                last_balance_revision=last_balance_revision,
            )
        await self._anonymize_reward_rows(user_id, tombstone, session)
        for collection_name, field in RETAINED_USER_REFERENCES[1:]:
            await self.db[collection_name].update_many(
                {field: user_id},
                {"$set": {field: tombstone, "target_user_deleted": True}},
                session=session,
            )
        await self.db["developer_user_creation_audit"].update_many(
            {"created_user_id": tombstone},
            {"$set": {"username": "Deleted user", "created_user_deleted": True}},
            session=session,
        )
        # An account that is no longer in the current developer allowlist may
        # still appear as the actor on immutable historical developer records.
        # Keep those events while replacing the historical actor reference.
        for collection_name in (
            "developer_cramcoin_adjustments",
            "developer_chapter_access_ledger",
            "developer_level_adjustments",
            "developer_user_creation_audit",
            "developer_content_audit",
            "question_versions",
            DELETION_LEDGER,
        ):
            await self.db[collection_name].update_many(
                {"developer_user_id": user_id},
                {"$set": {"developer_user_id": tombstone, "developer_user_deleted": True}},
                session=session,
            )
        for collection_name in (
            "cramcoin_balance_events",
            "cramcoin_balance_baselines",
            "leaderboard_population_events",
            "leaderboard_ranking_snapshots",
        ):
            await self.db[collection_name].update_many(
                {"user_id": user_id},
                {"$set": {"user_id": tombstone, "account_deleted": True}},
                session=session,
            )
        # A former developer may also be recorded as the grantor inside other
        # users' embedded entitlements. Preserve each entitlement while
        # replacing that historical actor reference.
        await self.users.update_many(
            {"chapter_entitlements.developer_user_id": user_id},
            {"$set": {
                "chapter_entitlements.$[entitlement].developer_user_id": tombstone,
                "chapter_entitlements.$[entitlement].developer_user_deleted": True,
            }},
            array_filters=[{"entitlement.developer_user_id": user_id}],
            session=session,
        )

    async def delete_user(self, developer_user_id: str, user_id: str, request) -> dict:
        target_id = self._normalize_user_id(user_id)
        developer_ids = get_developer_user_ids()
        if target_id == developer_user_id or target_id in developer_ids:
            raise HTTPException(status_code=409, detail="Developer accounts are protected from student-account deletion.")

        request_key = str(request.idempotency_key)
        fingerprint = self._request_fingerprint(target_id, request.reason)
        key_query = {"developer_user_id": developer_user_id, "idempotency_key": request_key}

        async def transaction_body(session):
            prior = await self.ledger.find_one(key_query, session=session)
            if prior:
                return self._replay(prior, fingerprint)

            matches = await self.users.count_documents({"id": target_id}, session=session)
            if matches == 0:
                raise HTTPException(status_code=404, detail="Student account not found.")
            if matches != 1:
                logger.error("Account deletion found duplicate internal user identifiers")
                raise HTTPException(status_code=503, detail="Account identity is ambiguous; deletion was not performed.")
            account = await self.users.find_one(
                {"id": target_id},
                {"_id": 1, "id": 1, "profile_picture_url": 1},
                session=session,
            )
            if not account:
                raise HTTPException(status_code=404, detail="Student account not found.")

            now = datetime.now(timezone.utc)
            deletion_id = str(uuid.uuid4())
            tombstone = f"deleted:{uuid.uuid4()}"
            response = {
                "deletion_id": deletion_id,
                "deleted_user_ref": tombstone,
                "outcome": "deleted",
                "message": "Account and associated personal learning data were deleted.",
                "deleted_at": now,
            }
            # Write the idempotency/audit record in the same transaction as the
            # deletion. The original account ID is represented only by a digest.
            await self.ledger.insert_one({
                "_id": deletion_id,
                "deletion_id": deletion_id,
                "developer_user_id": developer_user_id,
                "deleted_user_ref": tombstone,
                "request_fingerprint": fingerprint,
                "operation": "student_account_deleted",
                "reason": request.reason,
                "idempotency_key": request_key,
                "outcome": "deleted",
                "created_at": now,
                "response": response,
            }, session=session)

            await self._anonymize_retained_ledgers(
                target_id, tombstone, session, account.get("balance_history_revision", 0)
            )
            for collection_name in PERSONAL_COLLECTIONS:
                await self.db[collection_name].delete_many({"user_id": target_id}, session=session)

            # A completed registration is tied to the account it created. Remove
            # only completed registrations that name this exact internal user ID;
            # keep pending sessions and any registration belonging to another
            # account. This is part of the same transaction as account deletion.
            await self.db["pending_registrations"].delete_many(
                {"created_user_id": target_id, "status": "completed"},
                session=session,
            )

            await enqueue_profile_picture_cleanup(
                self.db, account.get("profile_picture_url"), tombstone, now, session
            )

            deleted = await self.users.delete_one({"_id": account["_id"], "id": target_id}, session=session)
            if getattr(deleted, "deleted_count", 0) != 1:
                raise HTTPException(status_code=409, detail="Student account changed during deletion; no deletion was committed.")
            return response

        client = getattr(self.db, "client", None)
        if client is None:
            raise HTTPException(status_code=503, detail="Account deletion requires transactional database support.")
        try:
            session = await client.start_session()
            async with session:
                result = await session.with_transaction(transaction_body)
        except HTTPException:
            raise
        except DuplicateKeyError:
            result = await self._reconcile(key_query, fingerprint)
        except Exception as error:
            logger.error("Account deletion transaction failed (%s)", type(error).__name__)
            result = await self._reconcile(key_query, fingerprint)
        # Only drain after with_transaction has returned (commit/replay). Failed
        # cleanup remains durable in the queue and is retried by later drains.
        await drain_profile_picture_cleanup_queue(self.db)
        return result

    async def _reconcile(self, key_query: dict, fingerprint: str) -> dict:
        try:
            record = await self.ledger.find_one(key_query)
        except Exception:
            logger.error("Account deletion outcome could not be reconciled")
            raise HTTPException(status_code=503, detail="Deletion outcome could not be confirmed. Retry only with the same idempotency key.") from None
        if record:
            return self._replay(record, fingerprint)
        raise HTTPException(status_code=503, detail="Deletion outcome could not be confirmed. Retry only with the same idempotency key.") from None


async def get_developer_account_deletion_service() -> DeveloperAccountDeletionService:
    from database.db import get_database
    return DeveloperAccountDeletionService(await get_database())
