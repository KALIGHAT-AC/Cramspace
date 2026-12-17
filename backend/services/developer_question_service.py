"""Versioned developer question management and active question counts."""
from datetime import datetime, timezone
import logging
import re
import uuid

from fastapi import HTTPException
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

from database.db import get_database

logger = logging.getLogger(__name__)
VERSION_COLLECTION = "question_versions"
AUDIT_COLLECTION = "developer_content_audit"
QUESTION_FIELDS = (
    "id", "subject_id", "chapter_id", "question", "options", "correct_answer",
    "points", "time_limit", "difficulty", "explanation", "image_url", "is_active",
    "version", "created_at", "updated_at",
)
VERSION_FIELDS = (
    "question_id", "version", "subject_id", "chapter_id", "question", "options",
    "correct_answer", "points", "time_limit", "difficulty", "explanation", "image_url",
    "is_active", "version_created_at", "developer_user_id", "origin",
)


def _public_question(document: dict) -> dict:
    result = {key: document.get(key) for key in QUESTION_FIELDS if key in document}
    result.setdefault("version", 1)
    result.setdefault("is_active", True)
    return result


def _snapshot(document: dict) -> dict:
    result = _public_question(document)
    result["options"] = list(result["options"])
    return result


class DeveloperQuestionService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.questions = db.questions
        self.chapters = db.chapters
        self.versions = db[VERSION_COLLECTION]
        self.audit = db[AUDIT_COLLECTION]

    async def list_questions(
        self,
        limit: int = 50,
        skip: int = 0,
        subject_id: str | None = None,
        chapter_id: str | None = None,
        is_active: bool | None = None,
        difficulty: str | None = None,
        search: str | None = None,
    ) -> dict:
        query = {}
        if subject_id is not None:
            query["subject_id"] = subject_id
        if chapter_id is not None:
            query["chapter_id"] = chapter_id
        if is_active is not None:
            query["is_active"] = is_active
        if difficulty is not None:
            query["difficulty"] = difficulty
        if search:
            query["question"] = {"$regex": re.escape(search.strip()), "$options": "i"}
        total = await self.questions.count_documents(query)
        cursor = self.questions.find(query).sort([("chapter_id", 1), ("question", 1)])
        documents = await cursor.skip(skip).limit(limit).to_list(length=limit)
        return {"items": [_public_question(item) for item in documents], "limit": limit, "skip": skip, "total": total}

    async def get_question(self, question_id: str) -> dict:
        document = await self.questions.find_one({"id": question_id})
        if not document:
            raise HTTPException(status_code=404, detail="Question not found.")
        return _public_question(document)

    async def get_versions(self, question_id: str) -> dict:
        current = await self.questions.find_one({"id": question_id})
        if not current:
            raise HTTPException(status_code=404, detail="Question not found.")
        cursor = self.versions.find({"question_id": question_id}).sort("version", 1)
        versions = await cursor.to_list(length=None)
        return {
            "question_id": question_id,
            "current_version": current.get("version", 1),
            "history_status": "versioned" if versions else "legacy_baseline_not_recorded",
            "versions": [{key: item.get(key) for key in VERSION_FIELDS if key in item} for item in versions],
        }

    @staticmethod
    def _version_document(question: dict, version: int, now: datetime,
                          developer_id: str | None, origin: str) -> dict:
        document = _snapshot(question)
        return {
            "_id": f"{question['id']}:{version}",
            "question_id": question["id"],
            "version": version,
            **{key: value for key, value in document.items() if key not in {"id", "version", "created_at", "updated_at"}},
            "version_created_at": now,
            "developer_user_id": developer_id,
            "origin": origin,
        }

    async def _audit_mutation(self, developer_id: str, entity_id: str, operation: str,
                              request_key: str, payload: dict, action) -> dict:
        key_query = {"developer_user_id": developer_id, "idempotency_key": request_key}

        def replay(record):
            if (record.get("entity_type") != "question"
                    or (operation != "question_created" and record.get("entity_id") != entity_id)
                    or record.get("operation") != operation
                    or record.get("request_payload") != payload):
                raise HTTPException(status_code=409, detail="Idempotency key was already used for a different content operation.")
            return record["response"]

        async def body(session):
            prior = await self.audit.find_one(key_query, session=session)
            if prior:
                return replay(prior)
            before, after, resolved_id, response = await action(session)
            now = datetime.now(timezone.utc)
            record_id = str(uuid.uuid4())
            await self.audit.insert_one({
                "_id": record_id,
                "record_id": record_id,
                "developer_user_id": developer_id,
                "entity_type": "question",
                "entity_id": resolved_id,
                "operation": operation,
                "previous_version": before.get("version") if before else None,
                "new_version": after.get("version") if after else None,
                "changed_fields": sorted(set((after or {}).keys()) - set((before or {}).keys())
                                          | {key for key in (after or {}) if before and before.get(key) != after.get(key)}),
                "before": before,
                "after": after,
                "reason": payload["reason"],
                "idempotency_key": request_key,
                "request_payload": payload,
                "created_at": now,
                "response": response,
            }, session=session)
            return response

        try:
            client = self.db.client
            if client is None:
                raise RuntimeError("MongoDB transaction client is unavailable")
            session = await client.start_session()
            async with session:
                return await session.with_transaction(body)
        except HTTPException:
            raise
        except DuplicateKeyError:
            return await self._reconcile(key_query, replay)
        except Exception as error:
            logger.error("Developer question transaction failed (%s)", type(error).__name__)
            return await self._reconcile(key_query, replay)

    async def _reconcile(self, key_query: dict, replay) -> dict:
        try:
            record = await self.audit.find_one(key_query)
        except Exception:
            logger.error("Developer question operation could not be reconciled")
            raise HTTPException(status_code=503, detail="Question operation outcome could not be confirmed. Retry with the same idempotency key.") from None
        if record:
            return replay(record)
        raise HTTPException(status_code=503, detail="Question operation could not be confirmed. Retry with the same idempotency key.") from None

    async def _recount_active(self, chapter_id: str, session) -> None:
        count = await self.questions.count_documents(
            {"chapter_id": chapter_id, "is_active": {"$ne": False}}, session=session
        )
        result = await self.chapters.update_one(
            {"id": chapter_id}, {"$set": {"questions_count": count}}, session=session
        )
        if getattr(result, "matched_count", 0) != 1:
            raise HTTPException(status_code=409, detail="Question chapter disappeared during the update.")

    async def create_question(self, developer_id: str, request) -> dict:
        question_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        chapter = await self.chapters.find_one({"id": request.chapter_id})
        if not chapter:
            raise HTTPException(status_code=404, detail="Chapter not found.")
        document = {
            "id": question_id,
            "subject_id": chapter["subject_id"],
            "chapter_id": request.chapter_id,
            "question": request.question,
            "options": list(request.options),
            "correct_answer": request.correct_answer,
            "points": request.points,
            "time_limit": request.time_limit,
            "difficulty": request.difficulty,
            "explanation": request.explanation,
            "image_url": request.image_url,
            "is_active": request.is_active,
            "version": 1,
            "created_at": now,
            "updated_at": now,
        }
        payload = request.model_dump(exclude={"idempotency_key"})

        async def action(session):
            current_chapter = await self.chapters.find_one({"id": request.chapter_id}, session=session)
            if not current_chapter:
                raise HTTPException(status_code=404, detail="Chapter not found.")
            await self.questions.insert_one(document, session=session)
            await self.versions.insert_one(
                self._version_document(document, 1, now, developer_id, "created"), session=session
            )
            if document["is_active"]:
                await self._recount_active(request.chapter_id, session)
            result = {"id": question_id, "version": 1, "question": _public_question(document), "outcome": "created"}
            return None, _snapshot(document), question_id, result

        return await self._audit_mutation(developer_id, question_id, "question_created", request.idempotency_key, payload, action)

    async def update_question(self, developer_id: str, question_id: str, request, forced_active: bool | None = None) -> dict:
        updates = request.model_dump(exclude={"reason", "idempotency_key"}, exclude_unset=True)
        if forced_active is not None:
            if updates:
                raise HTTPException(status_code=422, detail="Activation requests may contain only a reason and idempotency key.")
            updates = {"is_active": forced_active}
        if any(value is None and key != "explanation" and key != "image_url" for key, value in updates.items()):
            raise HTTPException(status_code=422, detail="Question fields cannot be null.")
        operation = (
            "question_activated" if updates.get("is_active") is True
            else "question_deactivated" if updates.get("is_active") is False
            else "question_updated"
        )
        payload = {"reason": request.reason, **updates}

        async def action(session):
            current = await self.questions.find_one({"id": question_id}, session=session)
            if not current:
                raise HTTPException(status_code=404, detail="Question not found.")
            current_version = current.get("version", 1)
            if not isinstance(current_version, int) or current_version < 1:
                raise HTTPException(status_code=409, detail="Question version state requires review.")
            merged = dict(current)
            merged.update(updates)
            options = merged.get("options", [])
            answer_index = merged.get("correct_answer")
            if not isinstance(answer_index, int) or answer_index < 0 or answer_index >= len(options):
                raise HTTPException(status_code=422, detail="Correct-answer index must reference an available option.")
            changed = {
                key: value for key, value in updates.items()
                if current.get(key, True if key == "is_active" else None) != value
            }
            if not changed:
                raise HTTPException(status_code=409, detail="Question already has the requested values.")

            now = datetime.now(timezone.utc)
            before = _snapshot(current)
            baseline = await self.versions.find_one({"question_id": question_id, "version": current_version}, session=session)
            if not baseline:
                if current_version != 1:
                    raise HTTPException(status_code=409, detail="Question version history is incomplete; edit was not applied.")
                await self.versions.insert_one(
                    self._version_document(current, 1, now, None, "legacy_baseline_captured_before_first_edit"),
                    session=session,
                )

            next_version = current_version + 1
            merged.update(changed)
            merged["version"] = next_version
            merged["updated_at"] = now
            version_document = self._version_document(merged, next_version, now, developer_id, "developer_edit")
            await self.versions.insert_one(version_document, session=session)
            update_fields = {**changed, "version": next_version, "updated_at": now}
            write_result = await self.questions.update_one(
                {"id": question_id},
                {"$set": update_fields}, session=session,
            )
            if getattr(write_result, "matched_count", 0) != 1:
                raise HTTPException(status_code=409, detail="Question changed concurrently; reload it before editing.")
            if ("is_active" in changed
                    and bool(current.get("is_active", True)) != bool(changed["is_active"])):
                await self._recount_active(current["chapter_id"], session)
            after = _snapshot(merged)
            result = {"id": question_id, "version": next_version, "question": _public_question(merged), "outcome": "updated"}
            return before, after, question_id, result

        return await self._audit_mutation(developer_id, question_id, operation, request.idempotency_key, payload, action)


async def get_developer_question_service() -> DeveloperQuestionService:
    db = await get_database()
    return DeveloperQuestionService(db)
