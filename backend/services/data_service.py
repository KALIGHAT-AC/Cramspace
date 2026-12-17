from motor.motor_asyncio import AsyncIOMotorDatabase
from models.quiz import Subject, Chapter, Question, Difficulty
from database.db import get_database
import uuid
import logging
import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

# Normal initialization is additive and never refreshes existing content.
CONTENT_VERSION = "1.2.0"
BOOTSTRAP_LEASE_SECONDS = 60
BOOTSTRAP_WAIT_SECONDS = 5
BOOTSTRAP_POLL_SECONDS = 0.1
logger = logging.getLogger(__name__)

# Image URLs for image-based questions
IMAGES = {
    "circuit": "https://images.unsplash.com/photo-1713557112617-e12d67bddc3a?w=600&q=80",
    "periodic_table": "https://images.unsplash.com/photo-1628864005140-7770b9b8e7dd?w=600&q=80",
    "artifact": "https://images.unsplash.com/photo-1767938072548-112727a13266?w=600&q=80",
    "wwii_poster": "https://images.unsplash.com/photo-1734547459585-744ad4bc0e2e?w=600&q=80",
    "book_cover": "https://images.unsplash.com/photo-1711185892790-4cabb6701cb8?w=600&q=80",
    "geometry": "https://images.unsplash.com/photo-1774731475952-4540d272006c?w=600&q=80",
    "stats_graph": "https://images.unsplash.com/photo-1772413438851-f6dd22c7ebe1?w=600&q=80",
}


class DataService:
    """Service for additive sample initialization and explicit content refresh."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.subjects_collection = db.subjects
        self.chapters_collection = db.chapters
        self.questions_collection = db.questions
        self.meta_collection = db.content_meta

    async def _get_content_marker(self) -> Optional[dict]:
        return await self.meta_collection.find_one({"key": "content_version"})

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(timezone.utc)

    async def _acquire_initialization_lease(self) -> Optional[str]:
        """Acquire the content marker's atomic, expiring bootstrap lease."""
        owner = uuid.uuid4().hex
        deadline = time.monotonic() + BOOTSTRAP_WAIT_SECONDS

        while True:
            now = self._utc_now()
            expiry = now + timedelta(seconds=BOOTSTRAP_LEASE_SECONDS)
            marker = await self._get_content_marker()

            if marker is None:
                try:
                    created = await self.meta_collection.find_one_and_update(
                        {"key": "content_version"},
                        {"$setOnInsert": {
                            "key": "content_version",
                            "status": "initializing",
                            "lock_owner": owner,
                            "lock_expires_at": expiry,
                            "lock_generation": 1,
                        }},
                        upsert=True,
                        return_document=ReturnDocument.AFTER,
                    )
                    if created and created.get("lock_owner") == owner:
                        return owner
                except DuplicateKeyError:
                    # Another process inserted the marker after our read.
                    # Retry immediately against that marker instead of sleeping
                    # through the bounded wait interval.
                    continue
            elif marker.get("status") == "initializing":
                acquired = await self.meta_collection.find_one_and_update(
                    {
                        "key": "content_version",
                        "status": "initializing",
                        "$or": [
                            {"lock_expires_at": {"$lte": now}},
                            {"lock_expires_at": {"$exists": False}},
                        ],
                    },
                    {
                        "$set": {"lock_owner": owner, "lock_expires_at": expiry},
                        "$inc": {"lock_generation": 1},
                    },
                    return_document=ReturnDocument.AFTER,
                )
                if acquired and acquired.get("lock_owner") == owner:
                    return owner
            else:
                # Completed or unknown marker state is never claimed here.
                return None

            if time.monotonic() >= deadline:
                return None
            await asyncio.sleep(BOOTSTRAP_POLL_SECONDS)

    async def _renew_initialization_lease(self, owner: str) -> None:
        now = self._utc_now()
        renewed = await self.meta_collection.update_one(
            {
                "key": "content_version",
                "status": "initializing",
                "lock_owner": owner,
                "lock_expires_at": {"$gt": now},
            },
            {"$set": {
                "lock_expires_at": now + timedelta(seconds=BOOTSTRAP_LEASE_SECONDS),
            }},
        )
        if getattr(renewed, "matched_count", 0) != 1:
            raise RuntimeError("Sample-content initialization lease was lost")

    async def _release_initialization_lease(self, owner: str) -> None:
        now = self._utc_now()
        await self.meta_collection.update_one(
            {
                "key": "content_version",
                "status": "initializing",
                "lock_owner": owner,
            },
            {"$set": {"lock_expires_at": now}, "$unset": {"lock_owner": ""}},
        )

    async def _complete_initialization(self, owner: str, version: str) -> None:
        now = self._utc_now()
        completed = await self.meta_collection.update_one(
            {
                "key": "content_version",
                "status": "initializing",
                "lock_owner": owner,
                "lock_expires_at": {"$gt": now},
            },
            {
                "$set": {"version": version, "status": "completed"},
                "$unset": {"lock_owner": "", "lock_expires_at": ""},
            },
        )
        if getattr(completed, "matched_count", 0) != 1:
            raise RuntimeError("Sample-content initialization lease was lost before completion")

    async def _set_current_version(self, version: str):
        query = {"key": "content_version"}
        update = {"$set": {"version": version, "status": "completed"}}
        try:
            await self.meta_collection.update_one(query, update, upsert=True)
        except DuplicateKeyError:
            # Another startup process may have created the uniquely keyed marker.
            await self.meta_collection.update_one(query, update, upsert=False)

    async def initialize_sample_data(self) -> bool:
        """Seed the bundled catalog once; afterward the database is authoritative."""
        try:
            await self._ensure_seed_indexes()
            marker = await self._get_content_marker()
        except Exception:
            logger.error("Unable to verify sample-content initialization indexes or metadata")
            return False

        # The marker means the initial catalog bootstrap completed. Do not replay
        # the bundled catalog on later startups: administrators may have renamed,
        # edited, deactivated, or intentionally removed sample records.
        if marker and marker.get("version"):
            logger.info("Sample-content bootstrap marker found; preserving database-managed content")
            return True

        # Resume only an explicitly marked first-time bootstrap. If content exists
        # without either marker state, ownership/history is ambiguous; fail closed
        # rather than reintroducing renamed legacy seed records.
        if marker and marker.get("status") != "initializing":
            logger.error("Sample-content marker is incomplete and cannot be safely resumed")
            return False
        if not marker:
            try:
                existing_content = any((
                    await self.subjects_collection.count_documents({}),
                    await self.chapters_collection.count_documents({}),
                    await self.questions_collection.count_documents({}),
                ))
                if existing_content:
                    logger.error("Content exists without a bootstrap marker; refusing to reseed")
                    return False
            except Exception:
                logger.error("Unable to establish safe sample-content bootstrap state")
                return False

        owner = None
        try:
            owner = await self._acquire_initialization_lease()
            if not owner:
                # Another initializer may have completed while we waited.
                latest = await self._get_content_marker()
                return bool(latest and latest.get("version"))

            # Recheck state after acquiring ownership; an earlier reader may have
            # observed a marker that was completed by another process.
            marker = await self._get_content_marker()
            if marker and marker.get("version"):
                return True
            if not marker or marker.get("status") != "initializing" or marker.get("lock_owner") != owner:
                return False

            return await self._refresh_content(
                drop_existing=False,
                update_version=True,
                lock_owner=owner,
            )
        except Exception:
            logger.error("Unable to acquire or maintain sample-content initialization ownership")
            return False
        finally:
            if owner:
                try:
                    await self._release_initialization_lease(owner)
                except Exception:
                    logger.error("Unable to release sample-content initialization lease")

    async def force_refresh_content(self) -> bool:
        """Destructively rebuild content regardless of version; admin-only path."""
        return await self._refresh_content()

    async def _ensure_seed_indexes(self):
        """Install uniqueness constraints used by idempotent seed inserts and marker."""
        await self.subjects_collection.create_index("id", unique=True)
        await self.chapters_collection.create_index("id", unique=True)
        await self.questions_collection.create_index("id", unique=True)
        await self.meta_collection.create_index("key", unique=True)

    async def _refresh_content(
        self,
        drop_existing: bool = True,
        update_version: bool = True,
        lock_owner: Optional[str] = None,
    ) -> bool:
        try:
            # Only explicit force refresh reaches this destructive branch. Normal
            # startup calls this method with drop_existing=False.
            if drop_existing:
                await self.subjects_collection.drop()
                await self.chapters_collection.drop()
                await self.questions_collection.drop()

            # A destructive force refresh removes content indexes; recreate the
            # uniqueness constraints before inserting the rebuilt catalog.
            if drop_existing:
                await self._ensure_seed_indexes()

            # Ensure query indexes as before (drop removes the old indexes).
            await self.subjects_collection.create_index("is_active")
            await self.chapters_collection.create_index([("subject_id", 1), ("order_index", 1)])
            await self.questions_collection.create_index([("subject_id", 1), ("chapter_id", 1)])
            await self.questions_collection.create_index("is_active")

            # ---------- SUBJECTS ----------
            subjects_data = [
                {"name": "Mathematics", "icon": "calculator", "color": "bg-blue-500"},
                {"name": "Science", "icon": "flask-conical", "color": "bg-green-500"},
                {"name": "History", "icon": "book-open", "color": "bg-amber-500"},
                {"name": "English", "icon": "pen-tool", "color": "bg-purple-500"},
                {"name": "Geography", "icon": "globe-2", "color": "bg-teal-500"},
            ]

            subject_ids = {}
            for sd in subjects_data:
                subject = Subject(id=self._sample_id("subject", sd["name"]), **sd)
                subject_id, _created = await self._ensure_sample_record(
                    self.subjects_collection,
                    subject.dict(),
                    {"name": subject.name},
                    f"subject {subject.name}",
                    lock_owner=lock_owner,
                )
                subject_ids[subject.name] = subject_id

            # ---------- CHAPTERS ----------
            chapters_data = [
                # Mathematics
                {"subject_name": "Mathematics", "name": "Algebra", "difficulty": Difficulty.MEDIUM, "order_index": 1, "is_locked": False, "unlock_cost": 0},
                {"subject_name": "Mathematics", "name": "Geometry", "difficulty": Difficulty.HARD, "order_index": 2, "is_locked": True, "unlock_cost": 500},
                {"subject_name": "Mathematics", "name": "Calculus", "difficulty": Difficulty.HARD, "order_index": 3, "is_locked": True, "unlock_cost": 1000},
                {"subject_name": "Mathematics", "name": "Statistics", "difficulty": Difficulty.EASY, "order_index": 4, "is_locked": False, "unlock_cost": 0},
                # Science
                {"subject_name": "Science", "name": "Physics", "difficulty": Difficulty.HARD, "order_index": 1, "is_locked": False, "unlock_cost": 0},
                {"subject_name": "Science", "name": "Chemistry", "difficulty": Difficulty.MEDIUM, "order_index": 2, "is_locked": True, "unlock_cost": 750},
                {"subject_name": "Science", "name": "Biology", "difficulty": Difficulty.MEDIUM, "order_index": 3, "is_locked": False, "unlock_cost": 0},
                # History
                {"subject_name": "History", "name": "Ancient History", "difficulty": Difficulty.MEDIUM, "order_index": 1, "is_locked": False, "unlock_cost": 0},
                {"subject_name": "History", "name": "Modern History", "difficulty": Difficulty.EASY, "order_index": 2, "is_locked": False, "unlock_cost": 0},
                {"subject_name": "History", "name": "World Wars", "difficulty": Difficulty.MEDIUM, "order_index": 3, "is_locked": True, "unlock_cost": 600},
                # English
                {"subject_name": "English", "name": "Grammar", "difficulty": Difficulty.EASY, "order_index": 1, "is_locked": False, "unlock_cost": 0},
                {"subject_name": "English", "name": "Literature", "difficulty": Difficulty.MEDIUM, "order_index": 2, "is_locked": True, "unlock_cost": 400},
                {"subject_name": "English", "name": "Writing Skills", "difficulty": Difficulty.HARD, "order_index": 3, "is_locked": True, "unlock_cost": 800},
                # Geography
                {"subject_name": "Geography", "name": "World Capitals", "difficulty": Difficulty.EASY, "order_index": 1, "is_locked": False, "unlock_cost": 0},
                {"subject_name": "Geography", "name": "Landforms", "difficulty": Difficulty.MEDIUM, "order_index": 2, "is_locked": True, "unlock_cost": 450},
            ]

            chapter_ids = {}
            newly_inserted_chapter_ids = set()
            for cd in chapters_data:
                if lock_owner:
                    await self._renew_initialization_lease(lock_owner)
                subject_name = cd.pop("subject_name")
                subject_id = subject_ids[subject_name]
                chapter = Chapter(
                    id=self._sample_id("chapter", f"{subject_id}:{cd['name']}"),
                    subject_id=subject_id,
                    **cd,
                )
                sample_chapter_id = chapter.id
                chapter_key = f"{subject_name}-{chapter.name}"
                chapter_id, created = await self._ensure_sample_record(
                    self.chapters_collection,
                    chapter.dict(),
                    {"subject_id": subject_id, "name": chapter.name},
                    f"chapter {subject_name}/{chapter.name}",
                )
                chapter_ids[chapter_key] = chapter_id
                if created or chapter_id == sample_chapter_id:
                    newly_inserted_chapter_ids.add(chapter_id)

            # ---------- QUESTIONS ----------
            questions_data = [
                # ===== Mathematics — Algebra =====
                {"sc": "Mathematics-Algebra", "question": "Solve for x: 2x + 5 = 13", "options": ["x = 3", "x = 4", "x = 5", "x = 6"], "correct_answer": 1, "points": 10, "time_limit": 30, "difficulty": Difficulty.EASY},
                {"sc": "Mathematics-Algebra", "question": "What is the value of x in x² - 4x + 4 = 0?", "options": ["x = 1", "x = 2", "x = 3", "x = 4"], "correct_answer": 1, "points": 15, "time_limit": 45, "difficulty": Difficulty.MEDIUM},
                {"sc": "Mathematics-Algebra", "question": "Simplify: (x + 3)(x - 3)", "options": ["x² - 9", "x² + 9", "x² - 6x - 9", "x² + 6x + 9"], "correct_answer": 0, "points": 12, "time_limit": 40, "difficulty": Difficulty.MEDIUM},
                {"sc": "Mathematics-Algebra", "question": "If f(x) = 2x + 1, what is f(3)?", "options": ["5", "6", "7", "8"], "correct_answer": 2, "points": 8, "time_limit": 25, "difficulty": Difficulty.EASY},
                {"sc": "Mathematics-Algebra", "question": "Solve the system: x + y = 5, x - y = 1", "options": ["x=3, y=2", "x=2, y=3", "x=4, y=1", "x=1, y=4"], "correct_answer": 0, "points": 18, "time_limit": 50, "difficulty": Difficulty.HARD},

                # ===== Mathematics — Geometry (LOCKED) =====
                {"sc": "Mathematics-Geometry", "question": "What is the area of a circle with radius 5?", "options": ["25π", "10π", "5π", "50π"], "correct_answer": 0, "points": 15, "time_limit": 35, "difficulty": Difficulty.MEDIUM},
                {"sc": "Mathematics-Geometry", "question": "In a right triangle, if one angle is 30°, what is the other acute angle?", "options": ["45°", "60°", "90°", "120°"], "correct_answer": 1, "points": 12, "time_limit": 30, "difficulty": Difficulty.EASY},
                {"sc": "Mathematics-Geometry", "question": "Look at this shape. What type of triangle is shown?", "options": ["Equilateral", "Isosceles", "Scalene", "Right-angled"], "correct_answer": 3, "points": 15, "time_limit": 35, "difficulty": Difficulty.MEDIUM, "image_url": IMAGES["geometry"]},

                # ===== Mathematics — Calculus (LOCKED) =====
                {"sc": "Mathematics-Calculus", "question": "What is the derivative of x²?", "options": ["x", "2x", "2x²", "x/2"], "correct_answer": 1, "points": 15, "time_limit": 35, "difficulty": Difficulty.MEDIUM},
                {"sc": "Mathematics-Calculus", "question": "What is the integral of 2x dx?", "options": ["x²", "x² + C", "2x²", "x + C"], "correct_answer": 1, "points": 18, "time_limit": 45, "difficulty": Difficulty.HARD},
                {"sc": "Mathematics-Calculus", "question": "What is the limit of (sin x)/x as x approaches 0?", "options": ["0", "1", "Infinity", "Undefined"], "correct_answer": 1, "points": 20, "time_limit": 50, "difficulty": Difficulty.HARD},

                # ===== Mathematics — Statistics =====
                {"sc": "Mathematics-Statistics", "question": "What is the mean of 2, 4, 6, 8, 10?", "options": ["4", "5", "6", "7"], "correct_answer": 2, "points": 10, "time_limit": 30, "difficulty": Difficulty.EASY},
                {"sc": "Mathematics-Statistics", "question": "What is the median of 3, 7, 9, 1, 5?", "options": ["3", "5", "7", "9"], "correct_answer": 1, "points": 10, "time_limit": 30, "difficulty": Difficulty.EASY},
                {"sc": "Mathematics-Statistics", "question": "Look at this graph. What trend does it show?", "options": ["Upward trend", "Downward trend", "No trend", "Cyclic trend"], "correct_answer": 1, "points": 15, "time_limit": 40, "difficulty": Difficulty.MEDIUM, "image_url": IMAGES["stats_graph"]},

                # ===== Science — Physics =====
                {"sc": "Science-Physics", "question": "What is the speed of light in vacuum?", "options": ["3 x 10⁸ m/s", "3 x 10⁷ m/s", "3 x 10⁹ m/s", "3 x 10⁶ m/s"], "correct_answer": 0, "points": 10, "time_limit": 25, "difficulty": Difficulty.EASY},
                {"sc": "Science-Physics", "question": "Which law states F = ma?", "options": ["First Law", "Second Law", "Third Law", "Law of Gravitation"], "correct_answer": 1, "points": 12, "time_limit": 30, "difficulty": Difficulty.EASY},
                {"sc": "Science-Physics", "question": "What is the SI unit of electric current?", "options": ["Volt", "Ampere", "Ohm", "Watt"], "correct_answer": 1, "points": 8, "time_limit": 20, "difficulty": Difficulty.EASY},
                {"sc": "Science-Physics", "question": "Look at this circuit. What components can you identify?", "options": ["Resistors only", "Resistors and capacitors", "Only LEDs", "Transformer circuit"], "correct_answer": 1, "points": 20, "time_limit": 60, "difficulty": Difficulty.HARD, "image_url": IMAGES["circuit"]},
                {"sc": "Science-Physics", "question": "What is the unit of force?", "options": ["Joule", "Newton", "Pascal", "Watt"], "correct_answer": 1, "points": 8, "time_limit": 20, "difficulty": Difficulty.EASY},

                # ===== Science — Chemistry (LOCKED) =====
                {"sc": "Science-Chemistry", "question": "What is the chemical formula for water?", "options": ["H2O", "CO2", "NaCl", "CH4"], "correct_answer": 0, "points": 5, "time_limit": 15, "difficulty": Difficulty.EASY},
                {"sc": "Science-Chemistry", "question": "Look at this periodic table. Which element group is highlighted?", "options": ["Noble gases", "Alkali metals", "Halogens", "Transition metals"], "correct_answer": 0, "points": 15, "time_limit": 30, "difficulty": Difficulty.MEDIUM, "image_url": IMAGES["periodic_table"]},
                {"sc": "Science-Chemistry", "question": "What is the atomic number of Carbon?", "options": ["4", "6", "8", "12"], "correct_answer": 1, "points": 10, "time_limit": 25, "difficulty": Difficulty.EASY},

                # ===== Science — Biology =====
                {"sc": "Science-Biology", "question": "What is the powerhouse of the cell?", "options": ["Nucleus", "Mitochondria", "Ribosome", "Golgi body"], "correct_answer": 1, "points": 10, "time_limit": 25, "difficulty": Difficulty.EASY},
                {"sc": "Science-Biology", "question": "How many chromosomes do humans have?", "options": ["23", "44", "46", "48"], "correct_answer": 2, "points": 12, "time_limit": 30, "difficulty": Difficulty.MEDIUM},
                {"sc": "Science-Biology", "question": "What process do plants use to make food?", "options": ["Respiration", "Photosynthesis", "Fermentation", "Digestion"], "correct_answer": 1, "points": 8, "time_limit": 20, "difficulty": Difficulty.EASY},

                # ===== History — Ancient History =====
                {"sc": "History-Ancient History", "question": "Which empire was ruled by Julius Caesar?", "options": ["Greek Empire", "Roman Empire", "Persian Empire", "Egyptian Empire"], "correct_answer": 1, "points": 10, "time_limit": 30, "difficulty": Difficulty.EASY},
                {"sc": "History-Ancient History", "question": "In which year did the Battle of Hastings take place?", "options": ["1066", "1054", "1072", "1089"], "correct_answer": 0, "points": 15, "time_limit": 35, "difficulty": Difficulty.MEDIUM},
                {"sc": "History-Ancient History", "question": "Look at this ancient artifact. Which civilization created it?", "options": ["Egyptian", "Greek", "Roman", "Mesopotamian"], "correct_answer": 0, "points": 18, "time_limit": 45, "difficulty": Difficulty.MEDIUM, "image_url": IMAGES["artifact"]},
                {"sc": "History-Ancient History", "question": "What writing system did ancient Egyptians use?", "options": ["Cuneiform", "Hieroglyphics", "Latin script", "Runes"], "correct_answer": 1, "points": 10, "time_limit": 25, "difficulty": Difficulty.EASY},

                # ===== History — Modern History =====
                {"sc": "History-Modern History", "question": "Who was the first President of the United States?", "options": ["Thomas Jefferson", "George Washington", "Abraham Lincoln", "John Adams"], "correct_answer": 1, "points": 8, "time_limit": 20, "difficulty": Difficulty.EASY},
                {"sc": "History-Modern History", "question": "The French Revolution began in which year?", "options": ["1776", "1789", "1804", "1815"], "correct_answer": 1, "points": 12, "time_limit": 30, "difficulty": Difficulty.MEDIUM},

                # ===== History — World Wars (LOCKED) =====
                {"sc": "History-World Wars", "question": "In which year did World War II end?", "options": ["1944", "1945", "1946", "1947"], "correct_answer": 1, "points": 12, "time_limit": 25, "difficulty": Difficulty.EASY},
                {"sc": "History-World Wars", "question": "Look at this vintage poster. What is its message?", "options": ["Enlist in the army", "Buy war bonds", "Ration food", "Support refugees"], "correct_answer": 1, "points": 20, "time_limit": 40, "difficulty": Difficulty.HARD, "image_url": IMAGES["wwii_poster"]},
                {"sc": "History-World Wars", "question": "Which country was NOT part of the Allied Powers in WWII?", "options": ["USA", "UK", "Italy", "USSR"], "correct_answer": 2, "points": 15, "time_limit": 35, "difficulty": Difficulty.MEDIUM},

                # ===== English — Grammar =====
                {"sc": "English-Grammar", "question": "Which is the correct plural form of 'child'?", "options": ["childs", "childrens", "children", "child"], "correct_answer": 2, "points": 8, "time_limit": 20, "difficulty": Difficulty.EASY},
                {"sc": "English-Grammar", "question": "Identify the verb: 'The cat sleeps peacefully.'", "options": ["cat", "sleeps", "peacefully", "the"], "correct_answer": 1, "points": 10, "time_limit": 25, "difficulty": Difficulty.EASY},
                {"sc": "English-Grammar", "question": "Which sentence is grammatically correct?", "options": ["She don't like apples.", "She doesn't like apples.", "She not like apples.", "She no like apples."], "correct_answer": 1, "points": 10, "time_limit": 25, "difficulty": Difficulty.EASY},

                # ===== English — Literature (LOCKED) =====
                {"sc": "English-Literature", "question": "Who wrote 'Romeo and Juliet'?", "options": ["Charles Dickens", "William Shakespeare", "Jane Austen", "Mark Twain"], "correct_answer": 1, "points": 12, "time_limit": 30, "difficulty": Difficulty.EASY},
                {"sc": "English-Literature", "question": "Look at this book cover. What genre does it likely represent?", "options": ["Romance", "Mystery", "Fantasy", "Biography"], "correct_answer": 2, "points": 15, "time_limit": 35, "difficulty": Difficulty.MEDIUM, "image_url": IMAGES["book_cover"]},
                {"sc": "English-Literature", "question": "Who wrote '1984'?", "options": ["Aldous Huxley", "George Orwell", "Ray Bradbury", "H.G. Wells"], "correct_answer": 1, "points": 12, "time_limit": 30, "difficulty": Difficulty.MEDIUM},

                # ===== English — Writing Skills (LOCKED) =====
                {"sc": "English-Writing Skills", "question": "What is a thesis statement?", "options": ["The first sentence of an essay", "The main argument of an essay", "A quote from a source", "The conclusion"], "correct_answer": 1, "points": 12, "time_limit": 30, "difficulty": Difficulty.MEDIUM},
                {"sc": "English-Writing Skills", "question": "Which is an example of a simile?", "options": ["Time is money", "He runs like the wind", "The stars danced", "Silence spoke volumes"], "correct_answer": 1, "points": 15, "time_limit": 35, "difficulty": Difficulty.MEDIUM},

                # ===== Geography — World Capitals =====
                {"sc": "Geography-World Capitals", "question": "What is the capital of Japan?", "options": ["Beijing", "Seoul", "Tokyo", "Bangkok"], "correct_answer": 2, "points": 8, "time_limit": 20, "difficulty": Difficulty.EASY},
                {"sc": "Geography-World Capitals", "question": "What is the capital of Australia?", "options": ["Sydney", "Melbourne", "Canberra", "Brisbane"], "correct_answer": 2, "points": 10, "time_limit": 25, "difficulty": Difficulty.MEDIUM},
                {"sc": "Geography-World Capitals", "question": "What is the capital of Brazil?", "options": ["Rio de Janeiro", "Sao Paulo", "Brasilia", "Salvador"], "correct_answer": 2, "points": 10, "time_limit": 25, "difficulty": Difficulty.MEDIUM},

                # ===== Geography — Landforms (LOCKED) =====
                {"sc": "Geography-Landforms", "question": "What is the tallest mountain in the world?", "options": ["K2", "Kangchenjunga", "Mount Everest", "Lhotse"], "correct_answer": 2, "points": 10, "time_limit": 25, "difficulty": Difficulty.EASY},
                {"sc": "Geography-Landforms", "question": "Which is the longest river in the world?", "options": ["Amazon", "Nile", "Mississippi", "Yangtze"], "correct_answer": 1, "points": 12, "time_limit": 30, "difficulty": Difficulty.MEDIUM},
            ]

            for qd in questions_data:
                sc = qd.pop("sc")
                chapter_id = chapter_ids[sc]
                subject_name = sc.split("-")[0]
                subject_id = subject_ids[subject_name]
                question = Question(
                    id=self._sample_id("question", f"{chapter_id}:{qd['question']}"),
                    subject_id=subject_id,
                    chapter_id=chapter_id,
                    **qd,
                )
                await self._ensure_sample_record(
                    self.questions_collection,
                    question.dict(),
                    {"subject_id": subject_id, "chapter_id": chapter_id, "question": question.question},
                    f"question {sc}/{question.question[:60]}",
                    lock_owner=lock_owner,
                )

            # Initialize counts only for chapters inserted by this bootstrap.
            # Existing counts are database-managed and must not be recalculated.
            for cid in chapter_ids.values():
                if cid not in newly_inserted_chapter_ids:
                    continue
                if lock_owner:
                    await self._renew_initialization_lease(lock_owner)
                count = await self.questions_collection.count_documents({"chapter_id": cid})
                chapter_doc = await self.chapters_collection.find_one({"id": cid})
                if chapter_doc:
                    if lock_owner:
                        await self._renew_initialization_lease(lock_owner)
                    await self.chapters_collection.update_one({"id": cid}, {"$set": {"questions_count": count}})

            if update_version:
                if lock_owner:
                    await self._complete_initialization(lock_owner, CONTENT_VERSION)
                else:
                    await self._set_current_version(CONTENT_VERSION)
            logger.info("Sample content v%s verified", CONTENT_VERSION)
            return True

        except Exception:
            logger.error("Sample content initialization failed")
            return False

    @staticmethod
    def _sample_id(record_type: str, natural_key: str) -> str:
        """Generate a stable application ID for a bundled sample record."""
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"cramspace:sample:{record_type}:{natural_key}"))

    async def _ensure_sample_record(
        self,
        collection,
        document: dict,
        natural_query: dict,
        label: str,
        lock_owner: Optional[str] = None,
    ) -> tuple[str, bool]:
        """Insert only when absent; return (stable ID, whether inserted)."""
        # Deterministic IDs let a renamed sample record remain discoverable
        # during an interrupted first-time bootstrap.
        existing = await collection.find_one({"id": document["id"]})
        if existing:
            existing_id = existing.get("id")
            if not existing_id:
                raise ValueError("Existing sample content has no application ID")
            return existing_id, False

        match_count = await collection.count_documents(natural_query)
        if match_count > 1:
            logger.error("Multiple existing records conflict with bundled %s; leaving them unchanged", label)
            raise ValueError("Ambiguous existing sample content")

        existing = await collection.find_one(natural_query)
        if existing:
            existing_id = existing.get("id")
            if not existing_id:
                logger.error("Existing %s has no application ID; leaving it unchanged", label)
                raise ValueError("Existing sample content has no application ID")
            return existing_id, False

        try:
            if lock_owner:
                await self._renew_initialization_lease(lock_owner)
            await collection.insert_one(document)
            return document["id"], True
        except DuplicateKeyError:
            # A parallel initializer may have inserted the deterministic ID after
            # our lookup. Accept only the matching natural-key record.
            existing = await collection.find_one({"id": document["id"]})
            if not existing:
                existing = await collection.find_one(natural_query)
            if existing:
                existing_id = existing.get("id")
                if existing_id:
                    return existing_id, False
            logger.error("Duplicate key conflicts with bundled %s; existing data was not changed", label)
            raise ValueError("Conflicting sample content")


async def get_data_service() -> DataService:
    db = await get_database()
    return DataService(db)
