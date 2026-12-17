"""Isolated versioning, question management, and quiz snapshot tests."""
import asyncio
import copy
import re
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.routing import APIRoute
from pydantic import ValidationError

from models.developer import DeveloperQuestionCreate, DeveloperQuestionStatusRequest, DeveloperQuestionUpdate
from models.quiz import QuizSubmission
from routes import developer as developer_routes
from services.developer_question_service import DeveloperQuestionService
from services.quiz_service import QuizService
from utils.developer_auth import require_developer


def matches(document, query):
    for key, expected in query.items():
        actual = document.get(key)
        if isinstance(expected, dict):
            if "$in" in expected and actual not in expected["$in"]:
                return False
            if "$ne" in expected and actual == expected["$ne"]:
                return False
            if "$regex" in expected and not re.search(expected["$regex"], str(actual or ""), re.I if expected.get("$options") == "i" else 0):
                return False
        elif actual != expected:
            return False
    return True


class Cursor:
    def __init__(self, docs):
        self.docs = copy.deepcopy(docs)

    def sort(self, fields, direction=None):
        fields = fields if isinstance(fields, list) else [(fields, direction)]
        for field, order in reversed(fields):
            self.docs.sort(key=lambda d: d.get(field, ""), reverse=order < 0)
        return self

    def skip(self, count):
        self.docs = self.docs[count:]
        return self

    def limit(self, count):
        self.docs = self.docs[:count]
        return self

    async def to_list(self, length=None):
        return copy.deepcopy(self.docs if length is None else self.docs[:length])

    def __aiter__(self):
        self.position = 0
        return self

    async def __anext__(self):
        if self.position >= len(self.docs):
            raise StopAsyncIteration
        item = copy.deepcopy(self.docs[self.position])
        self.position += 1
        return item


class Collection:
    def __init__(self, docs=()):
        self.docs = copy.deepcopy(list(docs))
        self.fail_insert = False

    def find(self, query=None, **kwargs):
        return Cursor([doc for doc in self.docs if matches(doc, query or {})])

    async def find_one(self, query, **kwargs):
        doc = next((item for item in self.docs if matches(item, query)), None)
        return copy.deepcopy(doc)

    async def count_documents(self, query, **kwargs):
        return sum(matches(doc, query) for doc in self.docs)

    async def insert_one(self, document, **kwargs):
        if self.fail_insert:
            raise RuntimeError("simulated insert failure")
        if document.get("_id") is not None and any(item.get("_id") == document.get("_id") for item in self.docs):
            from pymongo.errors import DuplicateKeyError
            raise DuplicateKeyError("duplicate _id")
        self.docs.append(copy.deepcopy(document))

    async def update_one(self, query, update, **kwargs):
        doc = next((item for item in self.docs if matches(item, query)), None)
        if doc is None:
            return SimpleNamespace(matched_count=0)
        doc.update(copy.deepcopy(update.get("$set", {})))
        return SimpleNamespace(matched_count=1)


class Session:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def with_transaction(self, callback):
        snapshot = {name: copy.deepcopy(collection.docs) for name, collection in self.db.collections.items()}
        try:
            return await callback(self)
        except Exception:
            for name, docs in snapshot.items():
                self.db.collections[name].docs = docs
            raise


class Client:
    def __init__(self, db):
        self.db = db

    async def start_session(self):
        return Session(self.db)


class Database:
    def __init__(self):
        self.subjects = Collection([{"id": "s1", "name": "Math", "is_active": True}])
        self.chapters = Collection([{
            "id": "c1", "subject_id": "s1", "name": "Algebra", "is_active": True,
            "is_locked": False, "questions_count": 0,
        }])
        self.questions = Collection()
        self.question_versions = Collection()
        self.developer_content_audit = Collection()
        self.users = Collection([{"id": "u1", "is_active": True, "unlocked_chapters": []}])
        self.quiz_attempts = Collection()
        self.daily_quests = Collection()
        self.collections = {name: getattr(self, name) for name in (
            "subjects", "chapters", "questions", "question_versions",
            "developer_content_audit", "users", "quiz_attempts", "daily_quests",
        )}
        self.client = Client(self)

    def __getitem__(self, name):
        return self.collections[name]


class DeveloperQuestionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.service = DeveloperQuestionService(self.db)
        self.developer_id = "dev1"

    def create_request(self, **overrides):
        values = {
            "chapter_id": "c1", "question": "What is 2 + 2?", "options": ["3", "4"],
            "correct_answer": 1, "points": 10, "time_limit": 30, "difficulty": "Easy",
            "reason": "Initial question setup", "idempotency_key": str(uuid4()),
        }
        values.update(overrides)
        return DeveloperQuestionCreate(**values)

    def update_request(self, **overrides):
        values = {"reason": "Reviewed question revision", "idempotency_key": str(uuid4())}
        values.update(overrides)
        return DeveloperQuestionUpdate(**values)

    async def create(self, **overrides):
        return await self.service.create_question(self.developer_id, self.create_request(**overrides))

    async def test_create_question_records_initial_version_audit_and_active_count(self):
        request = self.create_request(image_url="https://images.example.test/question.png")
        result = await self.service.create_question(self.developer_id, request)
        replay = await self.service.create_question(self.developer_id, request)
        self.assertEqual(result, replay)
        self.assertEqual(self.db.chapters.docs[0]["questions_count"], 1)
        self.assertEqual(len(self.db.questions.docs), 1)
        self.assertEqual(len(self.db.question_versions.docs), 1)
        self.assertEqual(self.db.question_versions.docs[0]["version"], 1)
        self.assertEqual(result["question"]["image_url"], "https://images.example.test/question.png")
        self.assertEqual(self.db.question_versions.docs[0]["image_url"], "https://images.example.test/question.png")
        self.assertEqual(self.db.developer_content_audit.docs[0]["developer_user_id"], self.developer_id)

    async def test_creation_rejects_missing_chapter_and_bad_question_shapes(self):
        with self.assertRaises(HTTPException) as caught:
            await self.create(chapter_id="missing")
        self.assertEqual(caught.exception.status_code, 404)
        for invalid in (
            {"options": ["one"], "correct_answer": 0},
            {"options": ["one", "two"], "correct_answer": 2},
            {"points": 0}, {"time_limit": 9}, {"unexpected": "field"},
        ):
            with self.assertRaises(ValidationError):
                self.create_request(**invalid)

    async def test_edit_appends_version_without_mutating_old_version(self):
        created = await self.create()
        qid = created["id"]
        old_version = copy.deepcopy(self.db.question_versions.docs[0])
        request = self.update_request(question="What is 2 + 3?", options=["4", "5"], correct_answer=1)
        edited = await self.service.update_question(self.developer_id, qid, request)
        self.assertEqual(edited["version"], 2)
        self.assertEqual(self.db.questions.docs[0]["version"], 2)
        self.assertEqual(self.db.question_versions.docs[0], old_version)
        self.assertEqual(len(self.db.question_versions.docs), 2)
        history = await self.service.get_versions(qid)
        self.assertEqual([item["version"] for item in history["versions"]], [1, 2])
        self.assertEqual(history["history_status"], "versioned")

    async def test_image_replacement_and_removal_are_immutable_question_versions(self):
        qid = (await self.create(image_url="https://legacy.example.test/old.jpg"))["id"]
        replacement = "/api/uploads/question-images/0123456789abcdef0123456789abcdef.png"
        edited = await self.service.update_question(
            self.developer_id, qid, self.update_request(image_url=replacement)
        )
        self.assertEqual(edited["question"]["image_url"], replacement)
        self.assertEqual(self.db.question_versions.docs[0]["image_url"], "https://legacy.example.test/old.jpg")
        self.assertEqual(self.db.question_versions.docs[1]["image_url"], replacement)

        removed = await self.service.update_question(self.developer_id, qid, self.update_request(image_url=None))
        self.assertIsNone(removed["question"]["image_url"])
        self.assertEqual(self.db.question_versions.docs[1]["image_url"], replacement)
        self.assertIsNone(self.db.question_versions.docs[2]["image_url"])

    async def test_successive_edits_increment_versions_and_idempotency_conflicts(self):
        qid = (await self.create())["id"]
        req = self.update_request(points=15)
        first = await self.service.update_question(self.developer_id, qid, req)
        replay = await self.service.update_question(self.developer_id, qid, req)
        self.assertEqual(first, replay)
        second = await self.service.update_question(self.developer_id, qid, self.update_request(points=20))
        self.assertEqual(second["version"], 3)
        with self.assertRaises(HTTPException) as caught:
            await self.service.update_question(self.developer_id, qid, self.update_request(points=18, idempotency_key=req.idempotency_key))
        self.assertEqual(caught.exception.status_code, 409)

    async def test_audit_failure_rolls_back_question_and_version_changes(self):
        qid = (await self.create())["id"]
        before_question = copy.deepcopy(self.db.questions.docs)
        before_versions = copy.deepcopy(self.db.question_versions.docs)
        before_count = self.db.chapters.docs[0]["questions_count"]
        self.db.developer_content_audit.fail_insert = True
        with self.assertRaises(HTTPException) as caught:
            await self.service.update_question(self.developer_id, qid, self.update_request(question="Changed?"))
        self.assertEqual(caught.exception.status_code, 503)
        self.assertEqual(self.db.questions.docs, before_question)
        self.assertEqual(self.db.question_versions.docs, before_versions)
        self.assertEqual(self.db.chapters.docs[0]["questions_count"], before_count)

    async def test_legacy_first_edit_captures_labeled_baseline(self):
        q = {"id": "legacy", "subject_id": "s1", "chapter_id": "c1", "question": "Old?",
             "options": ["A", "B"], "correct_answer": 0, "points": 2, "time_limit": 10,
             "difficulty": "Easy", "is_active": True}
        self.db.questions.docs.append(q)
        self.db.chapters.docs[0]["questions_count"] = 1
        history_before = await self.service.get_versions("legacy")
        self.assertEqual(history_before["history_status"], "legacy_baseline_not_recorded")
        result = await self.service.update_question(self.developer_id, "legacy", self.update_request(question="New?"))
        self.assertEqual(result["version"], 2)
        baseline = next(v for v in self.db.question_versions.docs if v["question_id"] == "legacy" and v["version"] == 1)
        self.assertEqual(baseline["origin"], "legacy_baseline_captured_before_first_edit")
        self.assertIsNone(baseline["developer_user_id"])

    async def test_activation_counts_only_active_questions_and_versions_state(self):
        created = await self.create()
        qid = created["id"]
        request = DeveloperQuestionStatusRequest(reason="Temporarily disable question", idempotency_key=str(uuid4()))
        await self.service.update_question(self.developer_id, qid, request, forced_active=False)
        self.assertEqual(self.db.chapters.docs[0]["questions_count"], 0)
        self.assertFalse(self.db.questions.docs[0]["is_active"])
        await self.service.update_question(
            self.developer_id, qid,
            DeveloperQuestionStatusRequest(reason="Restore approved question", idempotency_key=str(uuid4())),
            forced_active=True,
        )
        self.assertEqual(self.db.chapters.docs[0]["questions_count"], 1)
        self.assertEqual(len(self.db.question_versions.docs), 3)

    async def test_inactive_question_does_not_increment_count_until_activated(self):
        created = await self.create(is_active=False)
        self.assertEqual(self.db.chapters.docs[0]["questions_count"], 0)
        status_request = DeveloperQuestionStatusRequest(reason="Enable the question", idempotency_key=str(uuid4()))
        await self.service.update_question(self.developer_id, created["id"], status_request, forced_active=True)
        self.assertEqual(self.db.chapters.docs[0]["questions_count"], 1)

    async def test_question_filters_are_applied_and_correct_answer_is_developer_only(self):
        created = await self.create()
        qid = created["id"]
        result = await self.service.list_questions(search="2 + 2", difficulty="Easy", is_active=True)
        self.assertEqual(result["total"], 1)
        self.assertEqual((await self.service.get_question(qid))["correct_answer"], 1)
        self.assertEqual((await self.service.list_questions(search="not present"))["total"], 0)

    async def test_question_routes_are_all_developer_protected(self):
        routes = [r for r in developer_routes.router.routes if isinstance(r, APIRoute) and "/questions" in r.path]
        self.assertEqual(len(routes), 7)
        for route in routes:
            self.assertIn(require_developer, {dep.call for dep in route.dependant.dependencies})


class QuizSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.db.questions.docs = [
            {"id": "q1", "subject_id": "s1", "chapter_id": "c1", "question": "2+2?", "options": ["3", "4"],
             "correct_answer": 1, "points": 10, "time_limit": 30, "difficulty": "Easy", "is_active": True, "version": 1},
            {"id": "q2", "subject_id": "s1", "chapter_id": "c1", "question": "3+3?", "options": ["5", "6"],
             "correct_answer": 1, "points": 20, "time_limit": 30, "difficulty": "Easy", "is_active": True, "version": 1},
        ]
        self.quiz = QuizService(self.db)

    def start(self, limit=2):
        with patch("services.quiz_service.random.sample", side_effect=lambda values, count: values[:count]):
            return run_immediately(self.quiz.start_quiz("u1", "s1", "c1", limit))

    def submit(self, attempt_id, ids=("q1", "q2"), answers=None):
        answers = answers or [
            {"question_id": ids[0], "selected_answer": 1, "time_spent": 3},
            {"question_id": ids[1], "selected_answer": 1, "time_spent": 4},
        ]
        return run_immediately(self.quiz.submit_quiz("u1", QuizSubmission(quiz_attempt_id=attempt_id, answers=answers)))

    def test_start_snapshot_hides_answer_key_and_grades_after_question_edit(self):
        started = self.start()
        attempt = self.db.quiz_attempts.docs[0]
        self.assertEqual(attempt["snapshot_mode"], "start_snapshot")
        self.assertEqual(attempt["question_snapshots"][0]["correct_answer"], 1)
        self.assertTrue(all(not hasattr(question, "correct_answer") for question in started["questions"]))
        self.db.questions.docs[0].update({"question": "Changed after start", "correct_answer": 0, "points": 100, "version": 2, "is_active": False})
        result = self.submit(started["attempt_id"])
        self.assertEqual(result.total_score, 30)
        self.assertEqual(result.answers[0].question, "2+2?")
        self.assertEqual(result.answers[0].correct_answer, 1)

    def test_attempt_snapshot_and_review_preserve_original_image_reference(self):
        original_image = "https://legacy.example.test/original.png"
        self.db.questions.docs[0]["image_url"] = original_image
        started = self.start()
        attempt = self.db.quiz_attempts.docs[0]
        self.assertEqual(started["questions"][0].image_url, original_image)
        self.assertEqual(attempt["question_snapshots"][0]["image_url"], original_image)

        self.db.questions.docs[0]["image_url"] = "/api/uploads/question-images/new-image.webp"
        result = self.submit(started["attempt_id"])
        self.assertEqual(result.answers[0].image_url, original_image)
        self.assertEqual(attempt["question_snapshots"][0]["image_url"], original_image)

    def test_new_attempt_snapshots_latest_active_question_version(self):
        # Version edits are reflected in new attempts, while existing attempts retain
        # their already-captured question and answer data.
        question = self.db.questions.docs[0]
        question.update({"question": "Updated prompt", "correct_answer": 0, "points": 15, "version": 2})
        started = self.start(limit=1)
        snapshot = self.db.quiz_attempts.docs[-1]["question_snapshots"][0]
        self.assertEqual(snapshot["version"], 2)
        self.assertEqual(snapshot["question"], "Updated prompt")
        self.assertEqual(snapshot["correct_answer"], 0)
        self.assertFalse(hasattr(started["questions"][0], "correct_answer"))

    def test_deactivated_question_is_excluded_from_new_quiz_but_existing_snapshot_survives(self):
        started = self.start(limit=1)
        self.db.questions.docs[0]["is_active"] = False
        self.assertEqual(self.db.quiz_attempts.docs[0]["question_snapshots"][0]["id"], "q1")
        # The previously started attempt can still be submitted against its snapshot.
        result = self.submit(started["attempt_id"], ids=("q1",), answers=[{"question_id": "q1", "selected_answer": 1, "time_spent": 2}])
        self.assertEqual(result.correct_answers, 1)
        next_started = self.start(limit=1)
        self.assertEqual([question.id for question in next_started["questions"]], ["q2"])

    def test_legacy_in_progress_attempt_uses_explicit_fallback_and_survives_deactivation(self):
        attempt_id = "legacy-attempt"
        self.db.quiz_attempts.docs.append({
            "id": attempt_id, "user_id": "u1", "subject_id": "s1", "chapter_id": "c1",
            "questions": ["q1"], "total_questions": 1, "is_completed": False,
        })
        self.db.questions.docs[0]["is_active"] = False
        result = self.submit(attempt_id, ids=("q1",), answers=[{"question_id": "q1", "selected_answer": 1, "time_spent": 2}])
        self.assertEqual(result.correct_answers, 1)
        saved = self.db.quiz_attempts.docs[-1]
        self.assertEqual(saved["grading_snapshot_mode"], "legacy_current_question_fallback")

    def test_legacy_attempt_after_question_edit_fails_closed(self):
        self.db.questions.docs[0]["version"] = 2
        self.db.quiz_attempts.docs.append({
            "id": "legacy-attempt", "user_id": "u1", "subject_id": "s1", "chapter_id": "c1",
            "questions": ["q1"], "total_questions": 1, "is_completed": False,
        })
        with self.assertRaises(HTTPException) as caught:
            self.submit("legacy-attempt", ids=("q1",), answers=[{"question_id": "q1", "selected_answer": 1, "time_spent": 2}])
        self.assertEqual(caught.exception.status_code, 409)

    def test_completed_historical_result_remains_unchanged_after_bank_edit(self):
        started = self.start()
        self.submit(started["attempt_id"])
        saved_result = copy.deepcopy(self.db.quiz_attempts.docs[0]["result"])
        self.db.questions.docs[0].update({"question": "New bank text", "correct_answer": 0, "is_active": False})
        self.assertEqual(self.db.quiz_attempts.docs[0]["result"], saved_result)


def run_immediately(coroutine):
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    raise AssertionError("Isolated test unexpectedly performed asynchronous I/O")


if __name__ == "__main__":
    unittest.main()
