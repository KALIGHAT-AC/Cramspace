"""Developer-only subject and chapter management with an append-only audit trail."""
from datetime import datetime, timezone
import logging
import uuid

from fastapi import HTTPException, status
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from database.db import get_database

logger = logging.getLogger(__name__)
CONTENT_AUDIT_COLLECTION = "developer_content_audit"

SUBJECT_FIELDS = ("id", "name", "icon", "color", "description", "is_active", "created_at")
CHAPTER_FIELDS = (
    "id", "subject_id", "name", "description", "questions_count", "difficulty",
    "order_index", "is_active", "is_locked", "unlock_cost", "created_at",
)


def _safe_document(document: dict, fields: tuple[str, ...]) -> dict:
    return {key: document.get(key) for key in fields if key in document}


class DeveloperContentService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.subjects = db.subjects
        self.chapters = db.chapters
        self.audit = db[CONTENT_AUDIT_COLLECTION]

    async def list_subjects(self, limit: int = 50, skip: int = 0) -> dict:
        total = await self.subjects.count_documents({})
        cursor = self.subjects.find({}).sort("name", 1).skip(skip).limit(limit)
        documents = await cursor.to_list(length=limit)
        items = []
        for subject in documents:
            item = _safe_document(subject, SUBJECT_FIELDS)
            item["chapters_count"] = await self.chapters.count_documents({"subject_id": subject["id"]})
            items.append(item)
        return {"items": items, "limit": limit, "skip": skip, "total": total}

    async def get_subject(self, subject_id: str) -> dict:
        subject = await self.subjects.find_one({"id": subject_id})
        if not subject:
            raise HTTPException(status_code=404, detail="Subject not found.")
        result = _safe_document(subject, SUBJECT_FIELDS)
        result["chapters_count"] = await self.chapters.count_documents({"subject_id": subject_id})
        return result

    async def list_chapters(self, limit: int = 100, skip: int = 0, subject_id: str | None = None) -> dict:
        query = {"subject_id": subject_id} if subject_id else {}
        total = await self.chapters.count_documents(query)
        cursor = self.chapters.find(query).sort([("subject_id", 1), ("order_index", 1), ("name", 1)])
        documents = await cursor.skip(skip).limit(limit).to_list(length=limit)
        return {
            "items": [_safe_document(item, CHAPTER_FIELDS) for item in documents],
            "limit": limit, "skip": skip, "total": total,
        }

    async def get_chapter(self, chapter_id: str) -> dict:
        chapter = await self.chapters.find_one({"id": chapter_id})
        if not chapter:
            raise HTTPException(status_code=404, detail="Chapter not found.")
        return _safe_document(chapter, CHAPTER_FIELDS)

    async def _find_replay(self, developer_id: str, request_key: str) -> dict | None:
        return await self.audit.find_one({"developer_user_id": developer_id, "idempotency_key": request_key})

    @staticmethod
    def _request_payload(request) -> dict:
        return request.model_dump(exclude={"idempotency_key"})

    def _replay(self, record: dict, developer_id: str, entity_type: str, entity_id: str,
                operation: str, payload: dict) -> dict:
        if any((
            record.get("entity_type") != entity_type,
            operation != "created" and record.get("entity_id") != entity_id,
            record.get("operation") != operation,
            record.get("request_payload") != payload,
        )):
            raise HTTPException(status_code=409, detail="Idempotency key was already used for a different content operation.")
        return record["response"]

    async def _mutate(self, developer_id: str, entity_type: str, entity_id: str,
                      operation: str, request, action) -> dict:
        key = request.idempotency_key
        payload = self._request_payload(request)
        key_query = {"developer_user_id": developer_id, "idempotency_key": key}

        async def transaction_body(session):
            previous = await self.audit.find_one(key_query, session=session)
            if previous:
                return self._replay(previous, developer_id, entity_type, entity_id, operation, payload)
            before, after, resolved_id = await action(session)
            now = datetime.now(timezone.utc)
            response = {
                "id": resolved_id,
                "entity_type": entity_type,
                "operation": operation,
                "outcome": "applied",
                "entity": after,
            }
            record = {
                "_id": str(uuid.uuid4()),
                "record_id": str(uuid.uuid4()),
                "developer_user_id": developer_id,
                "entity_type": entity_type,
                "entity_id": resolved_id,
                "operation": operation,
                "before": before,
                "after": after,
                "reason": payload["reason"],
                "idempotency_key": key,
                "request_payload": payload,
                "created_at": now,
                "response": response,
            }
            await self.audit.insert_one(record, session=session)
            return response

        try:
            client = self.db.client
            if client is None:
                raise RuntimeError("MongoDB transaction client is unavailable")
            session = await client.start_session()
            async with session:
                return await session.with_transaction(transaction_body)
        except HTTPException:
            raise
        except DuplicateKeyError:
            return await self._reconcile(key_query, developer_id, entity_type, entity_id, operation, payload)
        except Exception as error:
            logger.error("Developer content transaction failed (%s)", type(error).__name__)
            return await self._reconcile(key_query, developer_id, entity_type, entity_id, operation, payload)

    async def _reconcile(self, key_query: dict, developer_id: str, entity_type: str,
                         entity_id: str, operation: str, payload: dict) -> dict:
        try:
            record = await self.audit.find_one(key_query)
        except Exception:
            logger.error("Developer content operation could not be reconciled")
            raise HTTPException(status_code=503, detail="Content operation outcome could not be confirmed. Retry with the same idempotency key.") from None
        if record:
            return self._replay(record, developer_id, entity_type, entity_id, operation, payload)
        raise HTTPException(status_code=503, detail="Content operation could not be confirmed. Retry with the same idempotency key.") from None

    @staticmethod
    def _assert_unique_name(documents: list[dict], name: str, except_id: str | None = None) -> None:
        normalized = name.casefold()
        if any(doc.get("id") != except_id and isinstance(doc.get("name"), str)
               and doc["name"].strip().casefold() == normalized for doc in documents):
            raise HTTPException(status_code=409, detail="A content record with this name already exists in this scope.")

    async def _serialize_chapter_order_change(self, subject_id: str, session) -> None:
        """Write the parent in the transaction so concurrent order changes conflict/retry."""
        result = await self.subjects.update_one(
            {"id": subject_id}, {"$inc": {"_chapter_order_revision": 1}}, session=session
        )
        if getattr(result, "matched_count", 0) != 1:
            raise HTTPException(status_code=404, detail="Parent subject not found.")

    async def create_subject(self, developer_id: str, request) -> dict:
        subject_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        document = {
            "id": subject_id, "name": request.name, "icon": request.icon,
            "color": request.color, "description": request.description,
            "is_active": request.is_active, "created_at": now,
        }

        async def action(session):
            docs = await self.subjects.find({}, session=session).to_list(length=None)
            self._assert_unique_name(docs, request.name)
            await self.subjects.insert_one(document, session=session)
            return None, _safe_document(document, SUBJECT_FIELDS) | {"chapters_count": 0}, subject_id

        return await self._mutate(developer_id, "subject", subject_id, "created", request, action)

    async def update_subject(self, developer_id: str, subject_id: str, request) -> dict:
        updates = request.model_dump(exclude={"reason", "idempotency_key"}, exclude_unset=True)
        if any(value is None and key != "description" for key, value in updates.items()):
            raise HTTPException(status_code=422, detail="Subject fields cannot be null.")

        async def action(session):
            current = await self.subjects.find_one({"id": subject_id}, session=session)
            if not current:
                raise HTTPException(status_code=404, detail="Subject not found.")
            if "name" in updates:
                docs = await self.subjects.find({}, session=session).to_list(length=None)
                self._assert_unique_name(docs, updates["name"], except_id=subject_id)
            before = _safe_document(current, SUBJECT_FIELDS)
            updated = dict(current)
            updated.update(updates)
            await self.subjects.update_one({"id": subject_id}, {"$set": updates}, session=session)
            after = _safe_document(updated, SUBJECT_FIELDS)
            after["chapters_count"] = await self.chapters.count_documents({"subject_id": subject_id}, session=session)
            return before, after, subject_id

        return await self._mutate(developer_id, "subject", subject_id, "updated", request, action)

    async def create_chapter(self, developer_id: str, request) -> dict:
        chapter_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        document = {
            "id": chapter_id, "subject_id": request.subject_id, "name": request.name,
            "description": request.description, "questions_count": 0,
            "difficulty": request.difficulty, "order_index": request.order_index,
            "is_active": request.is_active, "is_locked": request.is_locked,
            "unlock_cost": request.unlock_cost, "created_at": now,
        }

        async def action(session):
            subject = await self.subjects.find_one({"id": request.subject_id}, session=session)
            if not subject:
                raise HTTPException(status_code=404, detail="Parent subject not found.")
            await self._serialize_chapter_order_change(request.subject_id, session)
            docs = await self.chapters.find({"subject_id": request.subject_id}, session=session).to_list(length=None)
            self._assert_unique_name(docs, request.name)
            if any(item.get("order_index") == request.order_index for item in docs):
                raise HTTPException(status_code=409, detail="Chapter order is already used in this subject.")
            await self.chapters.insert_one(document, session=session)
            return None, _safe_document(document, CHAPTER_FIELDS), chapter_id

        return await self._mutate(developer_id, "chapter", chapter_id, "created", request, action)

    async def update_chapter(self, developer_id: str, chapter_id: str, request) -> dict:
        updates = request.model_dump(exclude={"reason", "idempotency_key"}, exclude_unset=True)
        if any(value is None and key != "description" for key, value in updates.items()):
            raise HTTPException(status_code=422, detail="Chapter fields cannot be null.")

        async def action(session):
            current = await self.chapters.find_one({"id": chapter_id}, session=session)
            if not current:
                raise HTTPException(status_code=404, detail="Chapter not found.")
            if "name" in updates:
                docs = await self.chapters.find({"subject_id": current["subject_id"]}, session=session).to_list(length=None)
                self._assert_unique_name(docs, updates["name"], except_id=chapter_id)
            if "order_index" in updates and updates["order_index"] != current.get("order_index"):
                await self._serialize_chapter_order_change(current["subject_id"], session)
                duplicate = await self.chapters.find_one({
                    "subject_id": current["subject_id"], "order_index": updates["order_index"],
                    "id": {"$ne": chapter_id},
                }, session=session)
                if duplicate:
                    raise HTTPException(status_code=409, detail="Chapter order is already used in this subject.")
            before = _safe_document(current, CHAPTER_FIELDS)
            updated = dict(current)
            updated.update(updates)
            await self.chapters.update_one({"id": chapter_id}, {"$set": updates}, session=session)
            return before, _safe_document(updated, CHAPTER_FIELDS), chapter_id

        return await self._mutate(developer_id, "chapter", chapter_id, "updated", request, action)


async def get_developer_content_service() -> DeveloperContentService:
    db = await get_database()
    return DeveloperContentService(db)
