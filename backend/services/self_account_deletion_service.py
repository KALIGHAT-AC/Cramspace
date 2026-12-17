"""Authenticated, transactional self-service account deletion."""
from datetime import datetime, timezone
import hashlib
import logging
from uuid import UUID

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from services.developer_account_deletion_service import (
    PERSONAL_COLLECTIONS,
    DeveloperAccountDeletionService,
)
from services.profile_picture_service import enqueue_profile_picture_cleanup
from utils.auth import verify_password
from utils.developer_auth import get_developer_user_ids

logger = logging.getLogger(__name__)
SELF_DELETION_LEDGER = "self_account_deletions"
SELF_DELETION_REASON = "Self-service account deletion requested after password reauthentication."


class SelfAccountDeletionService:
    def __init__(self, db):
        self.db = db
        self.users = db.users
        self.ledger = db[SELF_DELETION_LEDGER]
        # Reuse the established personal-data cleanup and historical-ledger
        # anonymization policy rather than maintaining a second copy.
        self.deletion_policy = DeveloperAccountDeletionService(db)

    @staticmethod
    def _normalize_user_id(user_id: str) -> str:
        try:
            return str(UUID(user_id))
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(status_code=401, detail="Could not validate credentials.") from None

    @staticmethod
    def _fingerprint(user_id: str, confirmation: str) -> str:
        # Password is deliberately excluded: it cannot safely be retained for
        # replay comparison after account deletion.
        return hashlib.sha256(
            f"self-account-deletion\0{user_id}\0{confirmation}".encode()
        ).hexdigest()

    @staticmethod
    def _scoped_key(user_id: str, request_key: str) -> str:
        return hashlib.sha256(
            f"self-account-deletion-key\0{user_id}\0{request_key}".encode()
        ).hexdigest()

    @staticmethod
    def _replay(record: dict, fingerprint: str) -> dict:
        if record.get("request_fingerprint") != fingerprint:
            raise HTTPException(status_code=409, detail="Idempotency key was already used for a different deletion request.")
        return record["response"]

    async def delete_current_user(self, authenticated_user_id: str, request) -> dict:
        user_id = self._normalize_user_id(authenticated_user_id)
        # Fail closed if the server cannot establish which accounts are
        # protected developer identities.
        request_key = str(request.idempotency_key)
        scoped_key = self._scoped_key(user_id, request_key)
        fingerprint = self._fingerprint(user_id, request.confirmation)

        async def transaction_body(session):
            prior = await self.ledger.find_one({"_id": scoped_key}, session=session)
            prior_fingerprint = fingerprint
            # Backward compatibility for deletion receipts created before keys
            # were namespaced by subject. Only the matching historical subject
            # fingerprint can replay; a foreign record remains indistinguishable
            # from no record to this caller.
            if not prior:
                legacy = await self.ledger.find_one({"_id": request_key}, session=session)
                if legacy and legacy.get("request_fingerprint") == self._legacy_fingerprint(user_id):
                    prior = legacy
                    prior_fingerprint = self._legacy_fingerprint(user_id)
            if prior:
                return self._replay(prior, prior_fingerprint)

            # Keep the existing fail-closed developer protection for new
            # mutations, after legitimate committed replay has been resolved.
            if user_id in get_developer_user_ids():
                raise HTTPException(status_code=409, detail="Protected developer accounts cannot be deleted here.")

            account = await self.users.find_one(
                {"id": user_id, "is_active": {"$ne": False}},
                {"_id": 1, "id": 1, "password_hash": 1, "profile_picture_url": 1},
                session=session,
            )
            if not account:
                raise HTTPException(status_code=404, detail="Account not found.")
            try:
                password_matches = verify_password(
                    request.password.get_secret_value(), account.get("password_hash", "")
                )
            except Exception:
                password_matches = False
            if not password_matches:
                raise HTTPException(status_code=403, detail="Password confirmation failed.")

            now = datetime.now(timezone.utc)
            tombstone = f"deleted:{UUID(request_key)}"
            response = {
                "outcome": "deleted",
                "message": "Your account and associated personal learning data have been permanently deleted.",
                "deleted_at": now,
            }
            await self.ledger.insert_one({
                "_id": scoped_key,
                "idempotency_key": request_key,
                "actor_user_ref": tombstone,
                "target_user_ref": tombstone,
                "operation": "self_account_deleted",
                "reason": SELF_DELETION_REASON,
                "request_fingerprint": fingerprint,
                "outcome": "deleted",
                "created_at": now,
                "response": response,
            }, session=session)

            await self.deletion_policy._anonymize_retained_ledgers(
                user_id, tombstone, session, account.get("balance_history_revision", 0)
            )
            for collection_name in PERSONAL_COLLECTIONS:
                await self.db[collection_name].delete_many({"user_id": user_id}, session=session)

            # Only a completed registration that names this exact account is
            # removed. Pending registrations and other users' registrations are
            # untouched.
            await self.db["pending_registrations"].delete_many(
                {"created_user_id": user_id, "status": "completed"}, session=session
            )

            await enqueue_profile_picture_cleanup(
                self.db, account.get("profile_picture_url"), tombstone, now, session
            )

            deleted = await self.users.delete_one(
                {"_id": account["_id"], "id": user_id, "password_hash": account.get("password_hash")},
                session=session,
            )
            if getattr(deleted, "deleted_count", 0) != 1:
                raise HTTPException(status_code=409, detail="Account changed during deletion; no deletion was committed.")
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
            result = await self._reconcile(scoped_key, request_key, user_id, fingerprint)
        except Exception as error:
            logger.error("Self-service account deletion failed (%s)", type(error).__name__)
            result = await self._reconcile(scoped_key, request_key, user_id, fingerprint)

        # The file is deleted only after the database commit. A durable queue
        # record remains if filesystem cleanup fails; startup retries it.
        from services.profile_picture_service import drain_profile_picture_cleanup_queue
        await drain_profile_picture_cleanup_queue(self.db)
        return result

    @staticmethod
    def _legacy_fingerprint(user_id: str) -> str:
        return hashlib.sha256(f"self-account-deletion\0{user_id}".encode()).hexdigest()

    async def _reconcile(self, scoped_key: str, request_key: str, user_id: str, fingerprint: str) -> dict:
        try:
            record = await self.ledger.find_one({"_id": scoped_key})
            record_fingerprint = fingerprint
            if not record:
                legacy = await self.ledger.find_one({"_id": request_key})
                if legacy and legacy.get("request_fingerprint") == self._legacy_fingerprint(user_id):
                    record = legacy
                    record_fingerprint = self._legacy_fingerprint(user_id)
        except Exception:
            logger.error("Self-service deletion outcome could not be reconciled")
            raise HTTPException(status_code=503, detail="Deletion outcome could not be confirmed. Do not submit a new request key.") from None
        if record:
            return self._replay(record, record_fingerprint)
        raise HTTPException(status_code=503, detail="Deletion outcome could not be confirmed. Do not submit a new request key.") from None


async def get_self_account_deletion_service() -> SelfAccountDeletionService:
    from database.db import get_database
    return SelfAccountDeletionService(await get_database())
