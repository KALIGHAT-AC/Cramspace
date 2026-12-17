"""Isolated quiz lifecycle tests backed only by in-memory collection fakes."""
import copy
import unittest

from fastapi import HTTPException

from models.quiz import QuizSubmission
from routes import quiz as quiz_routes
from services.quiz_service import QuizService


def run_immediately(coroutine):
    """Run async code that awaits only immediate in-memory fakes."""
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    raise AssertionError("Isolated test unexpectedly performed asynchronous I/O")


def matches(document, query):
    for key, expected in query.items():
        actual = document.get(key)
        if isinstance(expected, dict) and "$in" in expected:
            if actual not in expected["$in"]:
                return False
        elif actual != expected:
            return False
    return True


class FakeCursor:
    def __init__(self, documents):
        self.documents = documents
        self.index = 0

    def sort(self, *_args):
        return self

    def skip(self, *_args):
        return self

    def limit(self, *_args):
        return self

    async def to_list(self, length=None):
        return self.documents[:length] if length is not None else self.documents

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.index >= len(self.documents):
            raise StopAsyncIteration
        document = self.documents[self.index]
        self.index += 1
        return document


class FakeUpdateResult:
    def __init__(self, matched_count):
        self.matched_count = matched_count


class FakeCollection:
    def __init__(self, documents=()):
        self.documents = [copy.deepcopy(document) for document in documents]

    async def find_one(self, query):
        return next((doc for doc in self.documents if matches(doc, query)), None)

    def find(self, query):
        return FakeCursor([doc for doc in self.documents if matches(doc, query)])

    async def insert_one(self, document):
        self.documents.append(copy.deepcopy(document))

    async def update_one(self, query, update):
        document = next((doc for doc in self.documents if matches(doc, query)), None)
        if not document:
            return FakeUpdateResult(0)
        document.update(copy.deepcopy(update.get("$set", {})))
        return FakeUpdateResult(1)


class FakeDatabase:
    def __init__(self, chapter_locked=False):
        self.users = FakeCollection([{
            "id": "user-1", "is_active": True, "unlocked_chapters": []
        }])
        self.subjects = FakeCollection([{
            "id": "subject-1", "name": "Math", "is_active": True
        }])
        self.chapters = FakeCollection([{
            "id": "chapter-1", "subject_id": "subject-1", "name": "Algebra",
            "is_active": True, "is_locked": chapter_locked,
        }])
        self.questions = FakeCollection([
            {"id": "q1", "subject_id": "subject-1", "chapter_id": "chapter-1", "question": "2+2?", "options": ["3", "4"], "correct_answer": 1, "points": 10, "time_limit": 30, "difficulty": "Easy", "is_active": True, "explanation": "Basic addition."},
            {"id": "q2", "subject_id": "subject-1", "chapter_id": "chapter-1", "question": "3+3?", "options": ["5", "6"], "correct_answer": 1, "points": 20, "time_limit": 30, "difficulty": "Easy", "is_active": True},
            {"id": "q3", "subject_id": "subject-1", "chapter_id": "chapter-1", "question": "5+5?", "options": ["10", "11"], "correct_answer": 0, "points": 30, "time_limit": 30, "difficulty": "Easy", "is_active": True},
        ])
        self.quiz_attempts = FakeCollection()
        self.daily_quests = FakeCollection()


class FakeUserService:
    def __init__(self):
        self.stats_updates = []

    async def update_user_stats(self, user_id, correct, total, seconds, coins, source_id=None):
        self.stats_updates.append((user_id, correct, total, seconds, coins))
        return True


class QuizLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDatabase()
        self.service = QuizService(self.db)

    def start(self, service=None):
        from unittest.mock import patch
        with patch("services.quiz_service.random.sample", side_effect=lambda items, count: items[:count]):
            return run_immediately(quiz_routes.get_quiz_questions(
                "subject-1", "chapter-1", 10, "user-1", service or self.service
            ))

    def submission(self, answers, attempt_id):
        return QuizSubmission(quiz_attempt_id=attempt_id, answers=answers, total_time=9999)

    def test_start_returns_attempt_id_and_questions_without_correct_answers(self):
        started = self.start()
        self.assertTrue(started["attempt_id"])
        self.assertEqual([q.id for q in started["questions"]], ["q1", "q2", "q3"])
        self.assertEqual(self.db.quiz_attempts.documents[0]["id"], started["attempt_id"])
        self.assertTrue(all("correct_answer" not in q.dict() for q in started["questions"]))

    def test_locked_chapter_is_rejected_before_attempt_creation(self):
        db = FakeDatabase(chapter_locked=True)
        service = QuizService(db)
        with self.assertRaises(HTTPException) as caught:
            self.start(service)
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(db.quiz_attempts.documents, [])

    def test_attempt_ownership_is_enforced(self):
        started = self.start()
        payload = self.submission([
            {"question_id": qid, "selected_answer": 1, "time_spent": 2}
            for qid in ("q1", "q2", "q3")
        ], started["attempt_id"])
        with self.assertRaises(HTTPException) as caught:
            run_immediately(self.service.submit_quiz("other-user", payload))
        self.assertEqual(caught.exception.status_code, 404)

    def test_server_grades_answers_and_counts_incorrect_and_unanswered(self):
        started = self.start()
        payload = self.submission([
            {"question_id": "q1", "selected_answer": 1, "time_spent": 5},
            {"question_id": "q2", "selected_answer": 0, "time_spent": 4},
            {"question_id": "q3", "selected_answer": None, "time_spent": 30},
        ], started["attempt_id"])
        result = run_immediately(self.service.submit_quiz("user-1", payload))
        self.assertEqual(result.correct_answers, 1)
        self.assertEqual(result.incorrect_answers, 1)
        self.assertEqual(result.unanswered_questions, 1)
        self.assertEqual(result.total_questions, 3)
        self.assertEqual(result.total_score, 10)
        self.assertEqual(result.total_possible_score, 60)
        self.assertEqual(result.total_time, 39)  # server derives time from per-question entries
        self.assertEqual(result.answers[0].correct_answer, 1)
        self.assertTrue(result.answers[0].is_correct)

    def test_existing_twenty_percent_accuracy_bonus_is_calculated_server_side(self):
        from unittest.mock import patch
        with patch("services.quiz_service.random.sample", side_effect=lambda items, count: items[:count]):
            started = run_immediately(self.service.start_quiz("user-1", "subject-1", "chapter-1", 2))
        payload = self.submission([
            {"question_id": "q1", "selected_answer": 1, "time_spent": 3},
            {"question_id": "q2", "selected_answer": 1, "time_spent": 4},
        ], started["attempt_id"])
        result = run_immediately(self.service.submit_quiz("user-1", payload))
        self.assertEqual(result.accuracy, 100)
        self.assertEqual(result.total_score, 30)
        self.assertEqual(result.bonus_coins, 6)

    def test_nonmember_and_duplicate_question_ids_are_rejected(self):
        started = self.start()
        nonmember = self.submission([
            {"question_id": "q1", "selected_answer": 1, "time_spent": 1},
            {"question_id": "q2", "selected_answer": 0, "time_spent": 1},
            {"question_id": "other", "selected_answer": 0, "time_spent": 1},
        ], started["attempt_id"])
        with self.assertRaises(HTTPException) as caught:
            run_immediately(self.service.submit_quiz("user-1", nonmember))
        self.assertEqual(caught.exception.status_code, 422)

        duplicate = self.submission([
            {"question_id": "q1", "selected_answer": 1, "time_spent": 1},
            {"question_id": "q1", "selected_answer": 1, "time_spent": 1},
            {"question_id": "q3", "selected_answer": 0, "time_spent": 1},
        ], started["attempt_id"])
        with self.assertRaises(HTTPException) as caught:
            run_immediately(self.service.submit_quiz("user-1", duplicate))
        self.assertEqual(caught.exception.status_code, 422)

    def test_result_contract_and_evaluations_are_persisted_on_attempt(self):
        started = self.start()
        payload = self.submission([
            {"question_id": qid, "selected_answer": 1, "time_spent": 3}
            for qid in ("q1", "q2", "q3")
        ], started["attempt_id"])
        result = run_immediately(self.service.submit_quiz("user-1", payload))
        saved = self.db.quiz_attempts.documents[0]
        self.assertTrue(saved["is_completed"])
        self.assertEqual(saved["result"]["attempt_id"], started["attempt_id"])
        self.assertEqual(saved["result"]["total_questions"], 3)
        self.assertIn("incorrect_answers", saved["result"])
        self.assertEqual(len(saved["result"]["answers"]), 3)
        self.assertEqual(result.answers[0].explanation, "Basic addition.")

    def test_duplicate_submission_is_rejected_and_stats_are_awarded_once(self):
        started = self.start()
        payload = self.submission([
            {"question_id": qid, "selected_answer": 1, "time_spent": 3}
            for qid in ("q1", "q2", "q3")
        ], started["attempt_id"])
        user_service = FakeUserService()
        first = run_immediately(quiz_routes.submit_quiz(payload, "user-1", self.service, user_service))
        self.assertEqual(first.attempt_id, started["attempt_id"])
        self.assertEqual(len(user_service.stats_updates), 1)
        with self.assertRaises(HTTPException) as caught:
            run_immediately(quiz_routes.submit_quiz(payload, "user-1", self.service, user_service))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(len(user_service.stats_updates), 1)


if __name__ == "__main__":
    unittest.main()
