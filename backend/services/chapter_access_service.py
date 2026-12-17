"""Audited developer grants and revocations for individual chapter access."""
from datetime import datetime, timezone
import logging
import uuid

from fastapi import HTTPException, status
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from database.db import get_database
from models.developer import ChapterAccessMutationRequest

logger = logging.getLogger(__name__)
CHAPTER_ACCESS_LEDGER = "developer_chapter_access_ledger"


class DeveloperChapterAccessService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.users_collection = db.users
        self.chapters_collection = db.chapters
        self.ledger_collection = db[CHAPTER_ACCESS_LEDGER]

    @staticmethod
    def _public_record(record: dict) -> dict:
        return {
            "record_id": record["record_id"],
            "idempotency_key": record["idempotency_key"],
            "developer_user_id": record["developer_user_id"],
            "target_user_id": record["target_user_id"],
            "chapter_id": record["chapter_id"],
            "operation": record["operation"],
            "entitlement_source": record.get("entitlement_source"),
            "outcome": record["outcome"],
            "entitlement_id": record.get("entitlement_id"),
            "reason": record["reason"],
            "created_at": record["created_at"],
        }

    @staticmethod
    def _same_request(record: dict, developer_user_id: str, target_user_id: str,
                      chapter_id: str, operation: str,
                      request: ChapterAccessMutationRequest) -> bool:
        return all((
            record.get("developer_user_id") == developer_user_id,
            record.get("target_user_id") == target_user_id,
            record.get("chapter_id") == chapter_id,
            record.get("operation") == operation,
            record.get("reason") == request.reason,
        ))

    def _replay(self, record: dict, developer_user_id: str, target_user_id: str,
                chapter_id: str, operation: str,
                request: ChapterAccessMutationRequest) -> dict:
        if not self._same_request(record, developer_user_id, target_user_id, chapter_id, operation, request):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency key was already used for a different chapter-access operation.",
            )
        return self._public_record(record)

    async def change_access(
        self,
        developer_user_id: str,
        target_user_id: str,
        chapter_id: str,
        operation: str,
        request: ChapterAccessMutationRequest,
    ) -> dict:
        if operation not in {"grant", "revoke"}:
            raise ValueError("Unsupported chapter access operation")

        key_query = {
            "developer_user_id": developer_user_id,
            "idempotency_key": request.idempotency_key,
        }
        record_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc)

        async def apply_in_transaction(session):
            previous = await self.ledger_collection.find_one(key_query, session=session)
            if previous:
                return self._replay(
                    previous, developer_user_id, target_user_id, chapter_id, operation, request
                )

            user = await self.users_collection.find_one(
                {"id": target_user_id, "is_active": True}, session=session
            )
            chapter = await self.chapters_collection.find_one({"id": chapter_id}, session=session)
            if not user:
                outcome = "target_unavailable"
                source = None
                entitlement_id = None
            elif not chapter:
                outcome = "chapter_not_found"
                source = None
                entitlement_id = None
            else:
                entitlements = user.get("chapter_entitlements", [])
                matching = [
                    item for item in entitlements
                    if isinstance(item, dict) and item.get("chapter_id") == chapter_id
                ]
                if len(matching) > 1:
                    logger.error("Duplicate chapter entitlement records prevent safe access management")
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Chapter access records require review before they can be changed.",
                    )
                current = matching[0] if matching else None
                if current and current.get("source") not in {"purchase", "developer_grant"}:
                    logger.error("Unrecognized chapter entitlement source prevents safe access management")
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Chapter access records require review before they can be changed.",
                    )
                has_legacy_list_entry = chapter_id in user.get("unlocked_chapters", [])
                entitlement_id = current.get("entitlement_id") if current else None
                if operation == "grant":
                    source = current.get("source") if current else None
                    if source == "purchase":
                        outcome = "already_purchased"
                    elif source == "developer_grant":
                        outcome = "already_granted"
                    else:
                        entitlement_id = str(uuid.uuid4())
                        source = "developer_grant"
                        outcome = "granted"
                        entitlement = {
                            "entitlement_id": entitlement_id,
                            "chapter_id": chapter_id,
                            "source": "developer_grant",
                            "created_at": created_at,
                            "developer_user_id": developer_user_id,
                            "request_key": request.idempotency_key,
                            # Preserve unknown legacy access if the old list already
                            # contained this ID before the grant was recorded.
                            "legacy_access_preserved": has_legacy_list_entry,
                        }
                        updated = await self.users_collection.update_one(
                            {"id": target_user_id, "is_active": True},
                            {
                                "$addToSet": {
                                    "unlocked_chapters": chapter_id,
                                    "chapter_entitlements": entitlement,
                                },
                                "$set": {"updated_at": created_at},
                            },
                            session=session,
                        )
                        if getattr(updated, "matched_count", 0) != 1:
                            raise RuntimeError("Target account changed during chapter grant")
                else:
                    source = current.get("source") if current else None
                    if source == "purchase":
                        outcome = "protected_purchased_access"
                    elif source == "developer_grant":
                        outcome = "revoked"
                        preserve_legacy = bool(current.get("legacy_access_preserved", False))
                        pull = {"chapter_entitlements": {"chapter_id": chapter_id, "source": "developer_grant"}}
                        if not preserve_legacy:
                            pull["unlocked_chapters"] = chapter_id
                        updated = await self.users_collection.update_one(
                            {"id": target_user_id, "is_active": True},
                            {"$pull": pull, "$set": {"updated_at": created_at}},
                            session=session,
                        )
                        if getattr(updated, "matched_count", 0) != 1:
                            raise RuntimeError("Target account changed during chapter revocation")
                    elif has_legacy_list_entry:
                        source = "legacy_unknown"
                        outcome = "protected_legacy_access"
                    elif current:
                        source = "unknown"
                        outcome = "protected_unknown_entitlement"
                    else:
                        source = None
                        outcome = "no_access_to_revoke"

            record = {
                "_id": record_id,
                "record_id": record_id,
                "idempotency_key": request.idempotency_key,
                "developer_user_id": developer_user_id,
                "target_user_id": target_user_id,
                "chapter_id": chapter_id,
                "operation": operation,
                "entitlement_source": source,
                "outcome": outcome,
                "entitlement_id": entitlement_id,
                "reason": request.reason,
                "created_at": created_at,
            }
            await self.ledger_collection.insert_one(record, session=session)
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
            return await self._reconcile(key_query, developer_user_id, target_user_id, chapter_id, operation, request)
        except Exception as error:
            logger.error("Chapter access transaction failed (%s)", type(error).__name__)
            return await self._reconcile(key_query, developer_user_id, target_user_id, chapter_id, operation, request)

    async def _reconcile(self, key_query: dict, developer_user_id: str,
                         target_user_id: str, chapter_id: str, operation: str,
                         request: ChapterAccessMutationRequest) -> dict:
        try:
            record = await self.ledger_collection.find_one(key_query)
        except Exception:
            logger.error("Chapter access outcome could not be reconciled")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Chapter access outcome could not be confirmed. Retry with the same idempotency key.",
            ) from None
        if record:
            return self._replay(record, developer_user_id, target_user_id, chapter_id, operation, request)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Chapter access operation could not be confirmed. Retry with the same idempotency key.",
        ) from None

    async def get_history(self, target_user_id: str, limit: int = 50, skip: int = 0) -> dict:
        user = await self.users_collection.find_one(
            {"id": target_user_id},
            {"_id": 0, "id": 1, "unlocked_chapters": 1, "chapter_entitlements": 1},
        )
        if not user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target user not found.")

        # The append-only operation ledger contains grants/revocations, while
        # current entitlement records provide purchase provenance. Legacy list
        # entries intentionally remain unknown rather than being called purchases.
        ledger_total = await self.ledger_collection.count_documents({"target_user_id": target_user_id})
        cursor = self.ledger_collection.find({"target_user_id": target_user_id})
        cursor = cursor.sort("created_at", -1).limit(skip + limit)
        records = await cursor.to_list(length=skip + limit)
        entitlements = [item for item in user.get("chapter_entitlements", []) if isinstance(item, dict)]
        unlocked = set(item for item in user.get("unlocked_chapters", []) if isinstance(item, str))
        known_ids = {item.get("chapter_id") for item in entitlements if item.get("chapter_id")}
        chapter_ids = sorted(unlocked | known_ids)
        chapter_map = {}
        if chapter_ids:
            chapter_cursor = self.chapters_collection.find(
                {"id": {"$in": chapter_ids}},
                {"_id": 0, "id": 1, "name": 1, "is_active": 1, "is_locked": 1, "unlock_cost": 1},
            )
            chapter_map = {item["id"]: item async for item in chapter_cursor}

        def chapter_fields(chapter_id: str) -> dict:
            chapter = chapter_map.get(chapter_id, {})
            return {
                "chapter_id": chapter_id,
                "chapter_name": chapter.get("name"),
                "chapter_exists": bool(chapter),
                "current_global_status": {
                    "is_active": chapter.get("is_active"),
                    "is_locked": chapter.get("is_locked"),
                    "unlock_cost": chapter.get("unlock_cost"),
                },
            }

        items = []
        for record in records:
            items.append({**self._public_record(record), "record_type": "developer_operation", **chapter_fields(record["chapter_id"])})
        synthetic = []
        for entitlement in entitlements:
            chapter_id = entitlement.get("chapter_id")
            source = entitlement.get("source")
            if not chapter_id or source not in {"purchase", "developer_grant"}:
                continue
            if source == "purchase":
                synthetic.append({
                    "record_id": entitlement.get("entitlement_id"),
                    "idempotency_key": None,
                    "developer_user_id": None,
                    "target_user_id": target_user_id,
                    "chapter_id": chapter_id,
                    "operation": "purchase",
                    "entitlement_source": "purchase",
                    "outcome": "currently_entitled",
                    "entitlement_id": entitlement.get("entitlement_id"),
                    "reason": None,
                    "created_at": entitlement.get("created_at"),
                    "record_type": "current_entitlement_not_purchase_ledger",
                    **chapter_fields(chapter_id),
                })
        legacy_ids = {
            cid for cid in unlocked
            if cid not in {item.get("chapter_id") for item in entitlements if item.get("source") == "purchase"}
            and (
                cid not in {item.get("chapter_id") for item in entitlements if item.get("source") == "developer_grant"}
                or any(item.get("chapter_id") == cid and item.get("source") == "developer_grant" and item.get("legacy_access_preserved") for item in entitlements)
            )
        }
        for chapter_id in sorted(legacy_ids):
            synthetic.append({
                "record_id": None,
                "idempotency_key": None,
                "developer_user_id": None,
                "target_user_id": target_user_id,
                "chapter_id": chapter_id,
                "operation": "legacy_access",
                "entitlement_source": "unknown",
                "outcome": "currently_listed_access_origin_unknown",
                "entitlement_id": None,
                "reason": None,
                "created_at": None,
                "record_type": "current_legacy_entitlement",
                **chapter_fields(chapter_id),
            })
        combined = items + synthetic
        combined.sort(
            key=lambda item: (item.get("created_at") is not None, item.get("created_at") or datetime.min.replace(tzinfo=timezone.utc)),
            reverse=True,
        )
        return {
            "items": combined[skip:skip + limit],
            "limit": limit,
            "skip": skip,
            "total": ledger_total + len(synthetic),
        }


async def get_chapter_access_service() -> DeveloperChapterAccessService:
    db = await get_database()
    return DeveloperChapterAccessService(db)
