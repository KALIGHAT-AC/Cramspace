"""Isolated tests for developer subject/chapter management."""
import asyncio
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.routing import APIRoute
from pydantic import ValidationError
from routes import developer as developer_routes
from services.developer_content_service import DeveloperContentService
from services.quiz_service import QuizService
from utils.developer_auth import require_developer


def matches(doc, query):
    for key, expected in query.items():
        actual = doc.get(key)
        if isinstance(expected, dict):
            if "$ne" in expected and actual == expected["$ne"]:
                return False
        elif actual != expected:
            return False
    return True


class Cursor:
    def __init__(self, docs):
        self.docs = copy.deepcopy(docs)

    def sort(self, key, direction=None):
        fields = key if isinstance(key, list) else [(key, direction)]
        for field, order in reversed(fields):
            self.docs.sort(key=lambda d: d.get(field), reverse=order < 0)
        return self

    def skip(self, amount):
        self.docs = self.docs[amount:]
        return self

    def limit(self, amount):
        self.docs = self.docs[:amount]
        return self

    async def to_list(self, length=None):
        return copy.deepcopy(self.docs if length is None else self.docs[:length])


class Collection:
    def __init__(self, docs=()):
        self.docs = copy.deepcopy(list(docs))

    def find(self, query=None, **kwargs):
        return Cursor([d for d in self.docs if matches(d, query or {})])

    async def find_one(self, query, **kwargs):
        found = next((d for d in self.docs if matches(d, query)), None)
        return copy.deepcopy(found)

    async def count_documents(self, query, **kwargs):
        return sum(matches(d, query) for d in self.docs)

    async def insert_one(self, doc, **kwargs):
        if any(d.get("id") == doc.get("id") for d in self.docs):
            raise ValueError("duplicate id")
        self.docs.append(copy.deepcopy(doc))

    async def update_one(self, query, update, **kwargs):
        doc = next((d for d in self.docs if matches(d, query)), None)
        if not doc:
            return SimpleNamespace(matched_count=0)
        for field, amount in update.get("$inc", {}).items():
            doc[field] = doc.get(field, 0) + amount
        doc.update(copy.deepcopy(update.get("$set", {})))
        return SimpleNamespace(matched_count=1)


class Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def with_transaction(self, callback):
        return await callback(self)


class Client:
    async def start_session(self):
        return Session()


class Database:
    def __init__(self, subjects=(), chapters=(), questions=(), users=(), attempts=()):
        self.subjects = Collection(subjects)
        self.chapters = Collection(chapters)
        self.questions = Collection(questions)
        self.users = Collection(users)
        self.quiz_attempts = Collection(attempts)
        self.audit = Collection()
        self.client = Client()

    def __getitem__(self, name):
        if name == "developer_content_audit":
            return self.audit
        raise KeyError(name)


class ContentServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.subject = {
            "id": "subject-1", "name": "Math", "icon": "calculator", "color": "blue",
            "description": "Mathematics", "is_active": True,
        }
        self.chapter = {
            "id": "chapter-1", "subject_id": "subject-1", "name": "Algebra",
            "description": "Equations", "questions_count": 7, "difficulty": "Easy",
            "order_index": 1, "is_active": True, "is_locked": False, "unlock_cost": 0,
        }
        self.db = Database([self.subject], [self.chapter], [{"id": "q1", "chapter_id": "chapter-1"}])
        self.service = DeveloperContentService(self.db)

    def request(self, model, **data):
        base = {"reason": "Reviewed content maintenance", "idempotency_key": str(uuid4())}
        base.update(data)
        return model(**base)

    async def test_lists_include_inactive_content_and_counts(self):
        subjects = await self.service.list_subjects()
        chapters = await self.service.list_chapters()
        self.assertEqual(subjects["items"][0]["chapters_count"], 1)
        self.assertEqual(chapters["items"][0]["questions_count"], 7)

    async def test_subject_create_is_audited_and_idempotent(self):
        from models.developer import DeveloperSubjectCreate
        request = self.request(DeveloperSubjectCreate, name="Science", icon="flask", color="green")
        first = await self.service.create_subject("developer-1", request)
        replay = await self.service.create_subject("developer-1", request)
        self.assertEqual(first, replay)
        self.assertEqual(len(self.db.subjects.docs), 2)
        self.assertEqual(len(self.db.audit.docs), 1)
        self.assertEqual(self.db.audit.docs[0]["reason"], request.reason)

    async def test_duplicate_subject_name_is_rejected(self):
        from models.developer import DeveloperSubjectCreate
        request = self.request(DeveloperSubjectCreate, name=" math ", icon="calculator", color="blue")
        with self.assertRaises(HTTPException) as caught:
            await self.service.create_subject("developer-1", request)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(len(self.db.audit.docs), 0)

    async def test_subject_deactivation_preserves_chapters_questions_and_history(self):
        from models.developer import DeveloperSubjectUpdate
        request = self.request(DeveloperSubjectUpdate, is_active=False)
        before_chapters = copy.deepcopy(self.db.chapters.docs)
        before_questions = copy.deepcopy(self.db.questions.docs)
        await self.service.update_subject("developer-1", "subject-1", request)
        self.assertFalse(self.db.subjects.docs[0]["is_active"])
        self.assertEqual(self.db.chapters.docs, before_chapters)
        self.assertEqual(self.db.questions.docs, before_questions)
        self.assertEqual(self.db.audit.docs[0]["before"]["is_active"], True)
        self.assertEqual(self.db.audit.docs[0]["after"]["is_active"], False)

    async def test_chapter_create_validates_subject_and_initializes_count(self):
        from models.developer import DeveloperChapterCreate
        data = {"subject_id": "subject-1", "name": "Geometry", "difficulty": "Medium", "order_index": 2}
        created = await self.service.create_chapter("developer-1", self.request(DeveloperChapterCreate, **data))
        self.assertEqual(created["entity"]["questions_count"], 0)
        self.assertEqual(created["entity"]["subject_id"], "subject-1")
        self.assertEqual(len(self.db.audit.docs), 1)
        missing = self.request(DeveloperChapterCreate, **{**data, "subject_id": "missing", "name": "Other", "order_index": 3})
        with self.assertRaises(HTTPException) as caught:
            await self.service.create_chapter("developer-1", missing)
        self.assertEqual(caught.exception.status_code, 404)

    async def test_chapter_metadata_edit_preserves_count_relationships_and_other_records(self):
        from models.developer import DeveloperChapterUpdate
        request = self.request(DeveloperChapterUpdate, name="Algebra II", unlock_cost=500, is_locked=True)
        self.db.users.docs = [{"id": "u1", "unlocked_chapters": ["chapter-1"], "cramcoins": 300,
                               "chapter_entitlements": [{"chapter_id": "chapter-1", "source": "purchase"}]}]
        self.db.quiz_attempts.docs = [{"chapter_id": "chapter-1", "is_completed": True}]
        before_user = copy.deepcopy(self.db.users.docs)
        before_attempts = copy.deepcopy(self.db.quiz_attempts.docs)
        await self.service.update_chapter("developer-1", "chapter-1", request)
        changed = self.db.chapters.docs[0]
        self.assertEqual(changed["name"], "Algebra II")
        self.assertEqual(changed["unlock_cost"], 500)
        self.assertEqual(changed["questions_count"], 7)
        self.assertEqual(changed["subject_id"], "subject-1")
        self.assertEqual(self.db.questions.docs[0]["chapter_id"], "chapter-1")
        self.assertEqual(self.db.users.docs, before_user)
        self.assertEqual(self.db.quiz_attempts.docs, before_attempts)

    async def test_invalid_prices_and_fields_are_rejected(self):
        from models.developer import DeveloperChapterCreate, DeveloperChapterUpdate
        common = {"subject_id": "subject-1", "name": "New", "difficulty": "Easy", "order_index": 2}
        with self.assertRaises(ValidationError):
            self.request(DeveloperChapterCreate, **{**common, "unlock_cost": -1})
        with self.assertRaises(ValidationError):
            self.request(DeveloperChapterCreate, **{**common, "unlock_cost": True})
        with self.assertRaises(ValidationError):
            self.request(DeveloperChapterCreate, **{**common, "is_deleted": True})
        with self.assertRaises(ValidationError):
            self.request(DeveloperChapterUpdate, unlock_cost=1_000_000_001)

    async def test_duplicate_chapter_name_and_order_are_rejected(self):
        from models.developer import DeveloperChapterCreate, DeveloperChapterUpdate
        self.db.chapters.docs.append({**self.chapter, "id": "chapter-2", "name": "Geometry", "order_index": 2})
        create = self.request(DeveloperChapterCreate, subject_id="subject-1", name="ALgebra", difficulty="Easy", order_index=2)
        with self.assertRaises(HTTPException):
            await self.service.create_chapter("developer-1", create)
        update = self.request(DeveloperChapterUpdate, order_index=2)
        with self.assertRaises(HTTPException) as caught:
            await self.service.update_chapter("developer-1", "chapter-1", update)
        self.assertEqual(caught.exception.status_code, 409)

    async def test_idempotency_key_reuse_with_changed_payload_conflicts(self):
        from models.developer import DeveloperSubjectCreate
        key = str(uuid4())
        first = self.request(DeveloperSubjectCreate, name="Science", icon="flask", color="green", idempotency_key=key)
        await self.service.create_subject("developer-1", first)
        changed = self.request(DeveloperSubjectCreate, name="History", icon="book", color="orange", idempotency_key=key)
        with self.assertRaises(HTTPException) as caught:
            await self.service.create_subject("developer-1", changed)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(len(self.db.subjects.docs), 2)

    async def test_inactive_subject_hides_chapters_and_blocks_quiz_start(self):
        self.db.subjects.docs[0]["is_active"] = False
        quiz = QuizService(SimpleNamespace(
            subjects=self.db.subjects, chapters=self.db.chapters, users=Collection([{"id": "u1", "is_active": True}]),
            questions=Collection([{"id": "q1", "subject_id": "subject-1", "chapter_id": "chapter-1"}]),
            quiz_attempts=Collection(), daily_quests=Collection(),
        ))
        self.assertEqual(await quiz.get_chapters_by_subject("subject-1"), [])
        with self.assertRaises(HTTPException) as caught:
            await quiz.start_quiz("u1", "subject-1", "chapter-1")
        self.assertEqual(caught.exception.status_code, 404)

    async def test_developer_content_routes_require_developer(self):
        routes = [r for r in developer_routes.router.routes if isinstance(r, APIRoute) and ("/subjects" in r.path or "/chapters" in r.path)]
        self.assertEqual(len(routes), 8)
        for route in routes:
            self.assertIn(require_developer, {dep.call for dep in route.dependant.dependencies})


if __name__ == "__main__":
    unittest.main()
