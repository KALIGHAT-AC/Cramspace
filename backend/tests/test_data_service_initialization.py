"""Isolated non-destructive sample-content initialization tests."""
import copy
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

from pymongo.errors import DuplicateKeyError

from services.data_service import CONTENT_VERSION, DataService


def run_immediately(coroutine):
    """Run async code that only awaits immediate in-memory fakes."""
    try:
        coroutine.send(None)
    except StopIteration as completed:
        return completed.value
    raise AssertionError("Isolated initialization test unexpectedly performed asynchronous I/O")


def matches(document, query):
    for key, value in query.items():
        if key == "$or":
            if not any(matches(document, option) for option in value):
                return False
        elif isinstance(value, dict):
            current = document.get(key)
            for operator, expected in value.items():
                if operator == "$lte" and not (current is not None and current <= expected):
                    return False
                if operator == "$gt" and not (current is not None and current > expected):
                    return False
                if operator == "$exists" and ((key in document) != expected):
                    return False
        elif document.get(key) != value:
            return False
    return True


class FakeCollection:
    def __init__(self, documents=()):
        self.documents = [copy.deepcopy(doc) for doc in documents]
        self.unique_fields = []
        self.drop_calls = 0
        self.insert_calls = 0
        self.update_calls = 0
        self.index_calls = 0
        self.fail_insert_once = False
        self.simulate_race_insert_once = False
        self.simulate_race_upsert_once = False

    async def create_index(self, key, unique=False):
        self.index_calls += 1
        if unique and key not in self.unique_fields:
            values = [doc.get(key) for doc in self.documents]
            if len(values) != len(set(values)):
                raise DuplicateKeyError("existing duplicate values prevent unique index")
            self.unique_fields.append(key)
        return str(key)

    async def find_one(self, query):
        return next((doc for doc in self.documents if matches(doc, query)), None)

    async def find_one_and_update(self, query, update, upsert=False, return_document=None):
        existing = next((doc for doc in self.documents if matches(doc, query)), None)
        if existing is None and upsert:
            if self.simulate_race_upsert_once:
                self.simulate_race_upsert_once = False
                self.documents.append({"key": "content_version", "status": "initializing", "lock_owner": "other"})
                raise DuplicateKeyError("competing initializer inserted the unique metadata key")
            existing = copy.deepcopy(query)
            existing.update(copy.deepcopy(update.get("$setOnInsert", {})))
            existing.update(copy.deepcopy(update.get("$set", {})))
            self.documents.append(existing)
            self.insert_calls += 1
            return copy.deepcopy(existing)
        if existing is None:
            return None
        self.update_calls += 1
        existing.update(copy.deepcopy(update.get("$set", {})))
        for key, amount in update.get("$inc", {}).items():
            existing[key] = existing.get(key, 0) + amount
        for key in update.get("$unset", {}):
            existing.pop(key, None)
        return copy.deepcopy(existing)

    async def count_documents(self, query):
        return sum(1 for doc in self.documents if matches(doc, query))

    async def insert_one(self, document):
        if self.fail_insert_once:
            self.fail_insert_once = False
            raise RuntimeError("simulated isolated insert failure")
        if self.simulate_race_insert_once:
            self.simulate_race_insert_once = False
            self.documents.append(copy.deepcopy(document))  # represents the competing initializer
            raise DuplicateKeyError("competing initializer inserted this deterministic ID")
        for field in self.unique_fields:
            if any(existing.get(field) == document.get(field) for existing in self.documents):
                raise DuplicateKeyError("duplicate unique key")
        self.insert_calls += 1
        self.documents.append(copy.deepcopy(document))

    async def update_one(self, query, update, upsert=False):
        existing = next((doc for doc in self.documents if matches(doc, query)), None)
        if existing:
            self.update_calls += 1
            existing.update(copy.deepcopy(update.get("$set", {})))
            for key, amount in update.get("$inc", {}).items():
                existing[key] = existing.get(key, 0) + amount
            for key in update.get("$unset", {}):
                existing.pop(key, None)
            return type("UpdateResult", (), {"matched_count": 1})()
        if upsert:
            document = copy.deepcopy(query)
            document.update(copy.deepcopy(update.get("$setOnInsert", {})))
            document.update(copy.deepcopy(update.get("$set", {})))
            if self.simulate_race_upsert_once:
                self.simulate_race_upsert_once = False
                self.documents.append(document)  # represents the competing marker upsert
                raise DuplicateKeyError("competing initializer inserted the unique metadata key")
            await self.insert_one(document)
        return type("UpdateResult", (), {"matched_count": 0})()

    async def drop(self):
        self.drop_calls += 1
        self.documents.clear()


class FakeDatabase:
    def __init__(self):
        self.subjects = FakeCollection()
        self.chapters = FakeCollection()
        self.questions = FakeCollection()
        self.content_meta = FakeCollection()


class DataServiceInitializationTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDatabase()
        self.service = DataService(self.db)

    def test_first_initialization_inserts_seed_content_and_relationships_without_drop(self):
        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        self.assertEqual(len(self.db.subjects.documents), 5)
        self.assertEqual(len(self.db.chapters.documents), 15)
        self.assertEqual(len(self.db.questions.documents), 47)
        self.assertEqual(
            [collection.drop_calls for collection in (self.db.subjects, self.db.chapters, self.db.questions)],
            [0, 0, 0],
        )
        subject_ids = {doc["id"] for doc in self.db.subjects.documents}
        chapter_ids = {doc["id"] for doc in self.db.chapters.documents}
        self.assertTrue(all(doc["subject_id"] in subject_ids for doc in self.db.chapters.documents))
        self.assertTrue(all(doc["chapter_id"] in chapter_ids for doc in self.db.questions.documents))
        for chapter in self.db.chapters.documents:
            actual_questions = sum(question["chapter_id"] == chapter["id"] for question in self.db.questions.documents)
            self.assertEqual(chapter["questions_count"], actual_questions)
        self.assertEqual(self.db.content_meta.documents[0]["version"], CONTENT_VERSION)
        self.assertEqual(self.db.content_meta.documents[0]["status"], "completed")

    def test_repeat_initialization_adds_no_duplicates_or_unnecessary_updates(self):
        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        before = [copy.deepcopy(collection.documents) for collection in (
            self.db.subjects, self.db.chapters, self.db.questions, self.db.content_meta
        )]
        writes_before = [(c.insert_calls, c.update_calls) for c in (
            self.db.subjects, self.db.chapters, self.db.questions, self.db.content_meta
        )]
        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        after = [collection.documents for collection in (
            self.db.subjects, self.db.chapters, self.db.questions, self.db.content_meta
        )]
        writes_after = [(c.insert_calls, c.update_calls) for c in (
            self.db.subjects, self.db.chapters, self.db.questions, self.db.content_meta
        )]
        self.assertEqual(after, before)
        self.assertEqual(writes_after, writes_before)

    def test_missing_sample_records_are_inserted_during_marked_first_bootstrap(self):
        self.db.content_meta.documents.append({"key": "content_version", "status": "initializing"})
        existing_subject = {
            "id": self.service._sample_id("subject", "Mathematics"),
            "name": "Mathematics renamed during bootstrap",
            "icon": "custom-calculator",
            "color": "custom-color",
            "description": "Administrator edit",
            "is_active": False,
        }
        self.db.subjects.documents.append(copy.deepcopy(existing_subject))
        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        self.assertEqual(len(self.db.subjects.documents), 5)
        self.assertEqual(len(self.db.chapters.documents), 15)
        self.assertEqual(len(self.db.questions.documents), 47)
        self.assertIn(existing_subject, self.db.subjects.documents)
        self.assertEqual(self.db.content_meta.documents[0]["version"], CONTENT_VERSION)

    def test_duplicate_key_races_reuse_seed_record_and_metadata_marker(self):
        self.db.subjects.simulate_race_insert_once = True
        self.db.content_meta.simulate_race_upsert_once = True
        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        self.assertEqual(len(self.db.subjects.documents), 5)
        self.assertEqual(len(self.db.chapters.documents), 15)
        self.assertEqual(len(self.db.questions.documents), 47)
        marker = self.db.content_meta.documents[0]
        self.assertEqual(marker["key"], "content_version")
        self.assertEqual(marker["status"], "completed")
        self.assertEqual(marker["version"], CONTENT_VERSION)
        self.assertNotIn("lock_owner", marker)
        self.assertEqual([c.drop_calls for c in (self.db.subjects, self.db.chapters, self.db.questions)], [0, 0, 0])

    def test_unrelated_records_and_matching_legacy_ids_are_preserved(self):
        self.db.content_meta.documents.append({"key": "content_version", "status": "initializing"})
        legacy_subject = {
            "id": "legacy-math-id", "name": "Mathematics", "icon": "calculator",
            "color": "bg-blue-500", "description": None, "is_active": True,
        }
        unrelated_subject = {
            "id": "custom-subject", "name": "Electives", "icon": "star",
            "color": "bg-purple-500", "description": "Custom", "is_active": True,
        }
        legacy_algebra = {
            "id": "legacy-algebra-id", "subject_id": "legacy-math-id", "name": "Algebra",
            "description": None, "questions_count": 5, "difficulty": "Medium", "order_index": 1,
            "is_active": True, "is_locked": False, "unlock_cost": 0,
        }
        legacy_question = {
            "id": "legacy-q1", "subject_id": "legacy-math-id", "chapter_id": "legacy-algebra-id",
            "question": "Solve for x: 2x + 5 = 13", "options": ["x = 3", "x = 4", "x = 5", "x = 6"],
            "correct_answer": 1, "points": 10, "time_limit": 30, "difficulty": "Easy", "is_active": True,
        }
        self.db.subjects.documents.extend([copy.deepcopy(legacy_subject), copy.deepcopy(unrelated_subject)])
        self.db.chapters.documents.append(copy.deepcopy(legacy_algebra))
        self.db.questions.documents.append(copy.deepcopy(legacy_question))
        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        math = next(doc for doc in self.db.subjects.documents if doc["name"] == "Mathematics")
        self.assertEqual(math, legacy_subject)
        self.assertIn(unrelated_subject, self.db.subjects.documents)
        algebra = next(doc for doc in self.db.chapters.documents if doc["name"] == "Algebra")
        self.assertEqual(algebra, legacy_algebra)
        seeded_question = next(doc for doc in self.db.questions.documents if doc["question"] == legacy_question["question"])
        self.assertEqual(seeded_question, legacy_question)
        self.assertTrue(all(
            chapter["subject_id"] == "legacy-math-id"
            for chapter in self.db.chapters.documents
            if chapter["name"] in {"Algebra", "Geometry", "Calculus", "Statistics"}
        ))

    def test_unmarked_existing_content_fails_closed_without_reseeding(self):
        conflict = {
            "id": "custom-math", "name": "Mathematics", "icon": "custom-icon",
            "color": "bg-blue-500", "description": None, "is_active": True,
        }
        self.db.subjects.documents.append(copy.deepcopy(conflict))
        self.assertFalse(run_immediately(self.service.initialize_sample_data()))
        self.assertEqual(self.db.subjects.documents, [conflict])
        self.assertEqual(self.db.content_meta.documents, [])
        self.assertEqual(self.db.subjects.drop_calls, 0)

    def test_failed_insert_does_not_mark_complete_and_retry_finishes_idempotently(self):
        self.db.questions.fail_insert_once = True
        self.assertFalse(run_immediately(self.service.initialize_sample_data()))
        marker = self.db.content_meta.documents[0]
        self.assertEqual(marker["status"], "initializing")
        self.assertNotIn("version", marker)
        self.assertNotIn("lock_owner", marker)
        partial_counts = (
            len(self.db.subjects.documents), len(self.db.chapters.documents), len(self.db.questions.documents)
        )
        self.assertGreater(partial_counts[0], 0)
        self.assertEqual(partial_counts[2], 0)

        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        self.assertEqual(len(self.db.subjects.documents), 5)
        self.assertEqual(len(self.db.chapters.documents), 15)
        self.assertEqual(len(self.db.questions.documents), 47)
        self.assertEqual(self.db.content_meta.documents[0]["version"], CONTENT_VERSION)
        self.assertEqual([c.drop_calls for c in (self.db.subjects, self.db.chapters, self.db.questions)], [0, 0, 0])

    def test_completed_bootstrap_preserves_edits_renames_and_inactive_state(self):
        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        subject = self.db.subjects.documents[0]
        chapter = self.db.chapters.documents[0]
        question = self.db.questions.documents[0]
        subject.update({"name": "Administrator Subject", "icon": "custom-icon", "is_active": False})
        chapter.update({"name": "Administrator Chapter", "order_index": 99, "is_active": False, "questions_count": 123})
        question.update({"question": "Administrator question", "options": ["edited", "options"], "is_active": False})
        before = [copy.deepcopy(collection.documents) for collection in (
            self.db.subjects, self.db.chapters, self.db.questions, self.db.content_meta
        )]
        insert_counts = [collection.insert_calls for collection in (
            self.db.subjects, self.db.chapters, self.db.questions
        )]

        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        self.assertEqual([collection.documents for collection in (
            self.db.subjects, self.db.chapters, self.db.questions, self.db.content_meta
        )], before)
        self.assertEqual([collection.insert_calls for collection in (
            self.db.subjects, self.db.chapters, self.db.questions
        )], insert_counts)

    def test_completed_bootstrap_does_not_reinsert_renamed_or_removed_seed_records(self):
        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        renamed_subject = self.db.subjects.documents[0]
        renamed_subject["name"] = "Renamed Mathematics"
        self.db.questions.documents.pop()
        counts_before = (len(self.db.subjects.documents), len(self.db.chapters.documents), len(self.db.questions.documents))

        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        self.assertEqual(
            (len(self.db.subjects.documents), len(self.db.chapters.documents), len(self.db.questions.documents)),
            counts_before,
        )
        self.assertEqual(renamed_subject["name"], "Renamed Mathematics")

    def test_existing_legacy_ids_and_references_are_preserved_during_marked_resume(self):
        self.db.content_meta.documents.append({"key": "content_version", "status": "initializing"})
        legacy_subject = {
            "id": "legacy-math-id", "name": "Mathematics", "icon": "calculator",
            "color": "bg-blue-500", "description": None, "is_active": True,
        }
        legacy_chapter = {
            "id": "legacy-algebra-id", "subject_id": "legacy-math-id", "name": "Algebra",
            "description": None, "questions_count": 5, "difficulty": "Medium", "order_index": 1,
            "is_active": True, "is_locked": False, "unlock_cost": 0,
        }
        legacy_question = {
            "id": "legacy-q1", "subject_id": "legacy-math-id", "chapter_id": "legacy-algebra-id",
            "question": "Solve for x: 2x + 5 = 13", "options": ["x = 3", "x = 4", "x = 5", "x = 6"],
            "correct_answer": 1, "points": 10, "time_limit": 30, "difficulty": "Easy", "is_active": True,
        }
        self.db.subjects.documents.append(copy.deepcopy(legacy_subject))
        self.db.chapters.documents.append(copy.deepcopy(legacy_chapter))
        self.db.questions.documents.append(copy.deepcopy(legacy_question))

        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        self.assertIn(legacy_subject, self.db.subjects.documents)
        self.assertIn(legacy_chapter, self.db.chapters.documents)
        self.assertIn(legacy_question, self.db.questions.documents)
        self.assertEqual(legacy_chapter["subject_id"], legacy_subject["id"])
        self.assertEqual(legacy_question["subject_id"], legacy_subject["id"])
        self.assertEqual(legacy_question["chapter_id"], legacy_chapter["id"])

    def test_current_version_does_not_rewrite_existing_content(self):
        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        before = [copy.deepcopy(collection.documents) for collection in (
            self.db.subjects, self.db.chapters, self.db.questions
        )]
        updates = [collection.update_calls for collection in (
            self.db.subjects, self.db.chapters, self.db.questions, self.db.content_meta
        )]
        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        self.assertEqual([c.documents for c in (self.db.subjects, self.db.chapters, self.db.questions)], before)
        self.assertEqual([c.update_calls for c in (
            self.db.subjects, self.db.chapters, self.db.questions, self.db.content_meta
        )], updates)

    def test_startup_fails_if_content_initialization_returns_false(self):
        import server

        class FailedDataService:
            async def initialize_sample_data(self):
                return False

        async def no_op():
            return None

        async def get_failed_service():
            return FailedDataService()

        with patch.object(server, "get_jwt_secret", return_value="test-only-secret"), \
             patch.object(server, "connect_to_mongo", side_effect=no_op), \
             patch("services.data_service.get_data_service", side_effect=get_failed_service):
            with self.assertRaisesRegex(RuntimeError, "Backend startup failed"):
                run_immediately(server.startup_event())

    def test_lease_acquisition_and_active_owner_exclusion(self):
        owner = run_immediately(self.service._acquire_initialization_lease())
        self.assertTrue(owner)
        other = DataService(self.db)
        with patch("services.data_service.BOOTSTRAP_WAIT_SECONDS", 0):
            self.assertIsNone(run_immediately(other._acquire_initialization_lease()))
        self.assertEqual(self.db.content_meta.documents[0]["lock_owner"], owner)

    def test_expired_lease_can_be_recovered_by_another_initializer(self):
        old_owner = run_immediately(self.service._acquire_initialization_lease())
        self.db.content_meta.documents[0]["lock_expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        new_owner = run_immediately(DataService(self.db)._acquire_initialization_lease())
        self.assertNotEqual(old_owner, new_owner)
        self.assertEqual(self.db.content_meta.documents[0]["lock_owner"], new_owner)

    def test_non_owner_cannot_release_lease(self):
        owner = run_immediately(self.service._acquire_initialization_lease())
        run_immediately(self.service._release_initialization_lease("not-the-owner"))
        marker = self.db.content_meta.documents[0]
        self.assertEqual(marker["lock_owner"], owner)
        self.assertGreater(marker["lock_expires_at"], datetime.now(timezone.utc))

    def test_lost_owner_cannot_write_seed_records_or_complete(self):
        owner = run_immediately(self.service._acquire_initialization_lease())
        marker = self.db.content_meta.documents[0]
        marker["lock_owner"] = "replacement-owner"
        before = len(self.db.subjects.documents)
        with self.assertRaisesRegex(RuntimeError, "lease was lost"):
            run_immediately(self.service._ensure_sample_record(
                self.db.subjects,
                {"id": "new-seed", "name": "New seed"},
                {"name": "New seed"},
                "subject New seed",
                lock_owner=owner,
            ))
        self.assertEqual(len(self.db.subjects.documents), before)
        with self.assertRaisesRegex(RuntimeError, "lease was lost"):
            run_immediately(self.service._complete_initialization(owner, CONTENT_VERSION))
        self.assertNotEqual(marker.get("status"), "completed")

    def test_legitimate_owner_completes_and_releases_only_its_lease(self):
        self.assertTrue(run_immediately(self.service.initialize_sample_data()))
        marker = self.db.content_meta.documents[0]
        self.assertEqual(marker["status"], "completed")
        self.assertEqual(marker["version"], CONTENT_VERSION)
        self.assertNotIn("lock_owner", marker)

    def test_expired_owner_cannot_mark_bootstrap_completed(self):
        owner = run_immediately(self.service._acquire_initialization_lease())
        self.db.content_meta.documents[0]["lock_expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        with self.assertRaisesRegex(RuntimeError, "lease was lost"):
            run_immediately(self.service._complete_initialization(owner, CONTENT_VERSION))
        self.assertNotEqual(self.db.content_meta.documents[0].get("status"), "completed")


if __name__ == "__main__":
    unittest.main()
