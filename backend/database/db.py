from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from typing import Optional
import os

class Database:
    client: Optional[AsyncIOMotorClient] = None
    database: Optional[AsyncIOMotorDatabase] = None

db = Database()

async def get_database() -> AsyncIOMotorDatabase:
    """Get database instance."""
    return db.database

async def connect_to_mongo(*, initialize_indexes: bool = True):
    """Create database connection."""
    mongo_url = os.environ.get("MONGO_URL")
    if not mongo_url:
        raise ValueError("MONGO_URL environment variable is not set")
    
    db.client = AsyncIOMotorClient(mongo_url)
    db.database = db.client[os.environ.get("DB_NAME", "cramspace")]
    
    # Normal application startup requests indexes. Maintenance utilities may
    # connect read-only for preflight without making schema changes.
    if initialize_indexes:
        await create_indexes()

async def close_mongo_connection():
    """Close database connection."""
    if db.client:
        db.client.close()

async def create_indexes():
    """Create database indexes for optimal performance."""
    database = db.database
    
    # Users collection indexes
    await database.users.create_index("email", unique=True)
    # New normalized identities are unique without requiring a risky backfill:
    # legacy documents that lack the field are excluded and checked by the
    # application using a case-insensitive fallback.
    await database.users.create_index(
        "normalized_email",
        unique=True,
        partialFilterExpression={"normalized_email": {"$type": "string"}},
        name="uniq_users_normalized_email",
    )
    await database.users.create_index("in_game_name", unique=True)
    await database.users.create_index([("cramcoins", -1)])  # For leaderboard
    await database.users.create_index("is_active")
    await database.users.create_index("id")  # Developer lookup and user-ID directory search
    await database.users.create_index([("join_date", -1)])  # Developer directory registration ordering
    await database.user_stats.create_index("user_id")  # Developer inspection and profile-stat lookup
    
    # Questions collection indexes
    await database.questions.create_index([("subject_id", 1), ("chapter_id", 1)])
    await database.questions.create_index("is_active")
    
    # Quiz attempts indexes
    await database.quiz_attempts.create_index([("user_id", 1), ("completed_at", -1)])
    await database.quiz_attempts.create_index("is_completed")
    await database.quiz_attempts.create_index([("user_id", 1), ("is_completed", 1), ("quest_event_applied", 1)])
    
    # Subjects and chapters indexes
    await database.subjects.create_index("is_active")
    await database.chapters.create_index([("subject_id", 1), ("order_index", 1)])
    
    # Daily quests indexes
    await database.daily_quests.create_index([("user_id", 1), ("date", 1)])

    # Daily quest templates and reward ledger are created by the quest service.
    # Their deterministic _id values provide the unique creation/claim keys;
    # these secondary indexes support active-pool and per-user/day lookups.
    await database.quest_templates.create_index("is_active")
    await database.quest_reward_ledger.create_index([("user_id", 1), ("date", 1)])

    # Leaderboard reward periods are finalized atomically with their reward
    # documents; deterministic IDs prevent duplicate period/user rewards.
    await database.leaderboard_reward_periods.create_index(
        [("status", 1), ("end", 1)], name="leaderboard_reward_period_status_end"
    )
    await database.leaderboard_rewards.create_index(
        [("user_id", 1), ("created_at", -1)], name="leaderboard_reward_user_history"
    )
    await database.leaderboard_rewards.create_index(
        [("user_id", 1), ("status", 1), ("period_end", -1)],
        name="leaderboard_reward_user_claims",
    )
    # Historical spendable-balance timelines are append-only after a complete
    # baseline is activated. Revision uniqueness detects duplicate/missing writes.
    await database.cramcoin_balance_baselines.create_index(
        "captured_at", name="cramcoin_baseline_capture_time"
    )
    await database.cramcoin_balance_events.create_index(
        [("subject_key", 1), ("revision", 1)], unique=True,
        name="uniq_cramcoin_balance_subject_revision",
    )
    await database.cramcoin_balance_events.create_index(
        [("subject_key", 1), ("occurred_at", 1)], name="cramcoin_balance_subject_time"
    )
    await database.leaderboard_population_events.create_index(
        [("subject_key", 1), ("occurred_at", 1)], name="leaderboard_population_subject_time"
    )
    await database.leaderboard_ranking_snapshots.create_index(
        [("period_id", 1), ("rank", 1)], unique=True,
        name="uniq_leaderboard_snapshot_period_rank",
    )
    await database.leaderboard_ranking_snapshots.create_index(
        [("user_id", 1), ("cutoff_at", -1)], name="leaderboard_snapshot_user_history"
    )

    # Developer adjustments use a scoped idempotency key and a target-user
    # history index. The unique constraint prevents request-key replay records.
    await database.developer_cramcoin_adjustments.create_index(
        [("developer_user_id", 1), ("idempotency_key", 1)],
        unique=True,
        name="uniq_developer_adjustment_request",
    )
    await database.developer_cramcoin_adjustments.create_index(
        [("target_user_id", 1), ("created_at", -1)],
        name="developer_adjustment_user_history",
    )

    # Developer chapter access changes have their own append-only audit trail.
    await database.developer_chapter_access_ledger.create_index(
        [("developer_user_id", 1), ("idempotency_key", 1)],
        unique=True,
        name="uniq_developer_chapter_access_request",
    )
    await database.developer_chapter_access_ledger.create_index(
        [("target_user_id", 1), ("created_at", -1)],
        name="developer_chapter_access_user_history",
    )

    # Developer content changes are atomic with their append-only audit entry.
    await database.developer_content_audit.create_index(
        [("developer_user_id", 1), ("idempotency_key", 1)],
        unique=True,
        name="uniq_developer_content_request",
    )
    await database.developer_content_audit.create_index(
        [("entity_type", 1), ("entity_id", 1), ("created_at", -1)],
        name="developer_content_entity_history",
    )

    # Question versions are immutable snapshots keyed by stable question ID/version.
    await database.question_versions.create_index(
        [("question_id", 1), ("version", 1)],
        unique=True,
        name="uniq_question_version",
    )

    # Account deletion is atomic with its audit record and replay protection.
    await database.developer_account_deletions.create_index(
        [("developer_user_id", 1), ("idempotency_key", 1)],
        unique=True,
        name="uniq_developer_account_deletion_request",
    )

    # User initiated deletions use the request UUID as the unique document ID;
    # the timestamp indexes also ensure these transaction-written collections
    # exist before any deletion transaction attempts to use them.
    await database.self_account_deletions.create_index(
        "created_at", name="self_account_deletion_created_at"
    )
    await database.profile_picture_cleanup.create_index(
        "created_at", name="profile_picture_cleanup_created_at"
    )

    # Manual user-level assignments use a transactionally paired, append-only
    # audit record with a developer-scoped idempotency key.
    await database.developer_level_adjustments.create_index(
        [("developer_user_id", 1), ("idempotency_key", 1)],
        unique=True,
        name="uniq_developer_level_adjustment_request",
    )

    # Developer-provisioned accounts are initialized transactionally with this
    # append-only audit record; the unique scoped key makes retries idempotent.
    await database.developer_user_creation_audit.create_index(
        [("developer_user_id", 1), ("idempotency_key", 1)],
        unique=True,
        name="uniq_developer_user_creation_request",
    )
    await database.developer_user_creation_audit.create_index(
        [("created_user_id", 1), ("created_at", -1)],
        name="developer_user_creation_history",
    )
    await database.developer_level_adjustments.create_index(
        [("target_user_id", 1), ("created_at", -1)],
        name="developer_level_user_history",
    )

    # Pending registrations contain a password hash and a keyed OTP digest,
    # never a plaintext password or OTP. Expiry is still validated in code;
    # MongoDB TTL deletion is asynchronous and only provides cleanup.
    await database.pending_registrations.create_index(
        "registration_id", unique=True, name="uniq_pending_registration_id"
    )
    await database.pending_registrations.create_index(
        "registration_expires_at", expireAfterSeconds=0, name="ttl_pending_registration_expiry"
    )
    await database.registration_email_limits.create_index(
        "expires_at", expireAfterSeconds=0, name="ttl_registration_email_limit_expiry"
    )
    
    print("Database indexes created successfully")
