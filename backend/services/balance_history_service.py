"""Transaction-backed spendable-balance history for leaderboard snapshots.

History is deliberately unavailable until an operator activates a complete
baseline. Every balance writer must use ``apply_balance_change`` in the same
MongoDB transaction as its business operation.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError


META_ID = "spendable-balance-v1"
META_COLLECTION = "balance_history_meta"
BASELINE_COLLECTION = "cramcoin_balance_baselines"
EVENT_COLLECTION = "cramcoin_balance_events"
POPULATION_COLLECTION = "leaderboard_population_events"
RANKING_COLLECTION = "leaderboard_ranking_snapshots"
ALGORITHM_VERSION = "spendable-balance-v1"


def subject_key(user_id: str) -> str:
    return hashlib.sha256(f"cramspace-balance-history-v1:{user_id}".encode("utf-8")).hexdigest()


def event_key(user_id: str, event_type: str, source_id: str) -> str:
    return hashlib.sha256(f"{user_id}:{event_type}:{source_id}".encode("utf-8")).hexdigest()


class BalanceHistoryUnavailable(RuntimeError):
    pass


class BalanceHistoryConflict(RuntimeError):
    pass


def _history_time(value, field_name: str) -> datetime:
    """Normalize Mongo's naive-UTC BSON datetimes without guessing local time."""
    if not isinstance(value, datetime):
        raise BalanceHistoryUnavailable(f"Historical {field_name} timestamp is missing or invalid.")
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class BalanceHistoryService:
    def __init__(self, db):
        self.db = db
        self.meta = db[META_COLLECTION]
        self.baselines = db[BASELINE_COLLECTION]
        self.events = db[EVENT_COLLECTION]
        self.population = db[POPULATION_COLLECTION]

    async def require_active(self, session=None) -> dict:
        meta = await self.meta.find_one({"_id": META_ID, "status": "active"}, session=session)
        if not meta:
            raise BalanceHistoryUnavailable(
                "Spendable-balance history is not active; balance changes are temporarily unavailable."
            )
        return meta

    async def apply_balance_change(
        self,
        *,
        session,
        user_id: str,
        event_id: str,
        event_type: str,
        source_id: str,
        delta: int | None = None,
        new_balance: int | None = None,
        extra_update: dict | None = None,
        active_only: bool = True,
    ) -> dict:
        """CAS the wallet, assign DB time/revision, and append its event atomically."""
        await self.require_active(session)
        key = event_key(user_id, event_type, event_id)
        stored_source = event_key(user_id, event_type, source_id)
        existing = await self.events.find_one({"_id": key}, session=session)
        if existing:
            payload_matches = (
                existing.get("subject_key") == subject_key(user_id)
                and existing.get("source_id") == stored_source
                and (delta is None or existing.get("delta") == delta)
                and (new_balance is None or existing.get("after_balance") == new_balance)
            )
            if not payload_matches:
                raise BalanceHistoryConflict("Balance event id conflicts with a different operation.")
            return {"already_applied": True, "event": existing}

        query = {"id": user_id}
        if active_only:
            query["is_active"] = True
        user = await self.db.users.find_one(query, session=session)
        if not user:
            raise BalanceHistoryConflict("Active user was not found for the balance change.")
        subject = user.get("balance_history_subject_key") or subject_key(user_id)
        baseline = await self.baselines.find_one({"_id": subject}, session=session)
        if not baseline:
            raise BalanceHistoryUnavailable("User has no baseline; historical coverage is incomplete.")

        before = user.get("cramcoins", 0)
        revision = user.get("balance_history_revision", 0)
        if (not isinstance(before, int) or isinstance(before, bool) or before < 0
                or not isinstance(revision, int) or isinstance(revision, bool) or revision < 0):
            raise BalanceHistoryUnavailable("Stored balance history state is invalid.")
        if (delta is None) == (new_balance is None):
            raise ValueError("Specify exactly one of delta or new_balance.")
        after = before + delta if delta is not None else new_balance
        if not isinstance(after, int) or isinstance(after, bool) or after < 0 or after > 9_223_372_036_854_775_807:
            raise BalanceHistoryConflict("Resulting balance is outside the supported range.")
        if delta is not None and after - before != delta:
            raise BalanceHistoryConflict("Balance delta could not be validated.")

        update = dict(extra_update or {})
        if any("cramcoins" in fields for fields in update.values() if isinstance(fields, dict)):
            raise ValueError("extra_update must not modify cramcoins.")
        set_fields = dict(update.get("$set", {}))
        set_fields["cramcoins"] = after
        update["$set"] = set_fields
        inc_fields = dict(update.get("$inc", {}))
        inc_fields["balance_history_revision"] = 1
        update["$inc"] = inc_fields
        current_date = dict(update.get("$currentDate", {}))
        current_date["balance_history_at"] = True
        update["$currentDate"] = current_date
        query.update({
            "cramcoins": before,
            "balance_history_revision": revision,
        })
        updated = await self.db.users.find_one_and_update(
            query,
            update,
            projection={"id": 1, "cramcoins": 1, "balance_history_revision": 1, "balance_history_at": 1},
            return_document=ReturnDocument.AFTER,
            session=session,
        )
        if not updated:
            # Legacy rows without a revision are initialized only by the
            # baseline activation procedure; guessing here would hide gaps.
            raise BalanceHistoryConflict("Balance changed concurrently or history revision is missing.")

        event = {
            "_id": key,
            "user_id": user_id,
            "subject_key": subject,
            "before_balance": before,
            "after_balance": after,
            "delta": after - before,
            "event_type": event_type,
            "source_id": stored_source,
            "revision": updated["balance_history_revision"],
            "occurred_at": updated["balance_history_at"],
            "created_at": updated["balance_history_at"],
        }
        try:
            await self.events.insert_one(event, session=session)
        except DuplicateKeyError:
            raise BalanceHistoryConflict("Balance event identifier was already used.") from None
        return {"already_applied": False, "event": event, "user": updated}

    async def create_user_baseline(self, user: dict, session=None) -> None:
        """Record a newly created account's initial balance in its creation transaction."""
        await self.require_active(session)
        user_id = user["id"]
        balance = user.get("cramcoins", 0)
        if not isinstance(balance, int) or isinstance(balance, bool) or balance < 0:
            raise BalanceHistoryUnavailable("New account has an invalid initial balance.")
        await self.db.users.update_one(
            {"id": user_id, "balance_history_revision": {"$exists": False}},
            {"$set": {
                "balance_history_revision": 0,
                "balance_history_subject_key": subject_key(user_id),
            }, "$currentDate": {"balance_history_at": True}},
            session=session,
        )
        stored = await self.db.users.find_one({"id": user_id}, session=session)
        if not stored or stored.get("balance_history_revision") != 0:
            raise BalanceHistoryConflict("New account history state could not be initialized.")
        await self.baselines.insert_one({
            "_id": subject_key(user_id),
            "user_id": user_id,
            "subject_key": subject_key(user_id),
            "balance": balance,
            "revision": 0,
            "captured_at": stored["balance_history_at"],
            "is_active": bool(user.get("is_active", True)),
            "mongo_id": stored.get("_id"),
        }, session=session)

    async def activate_baseline(self, *, dry_run: bool = True, confirm: bool = False) -> dict:
        """Create a repeatable baseline while new application writers are gated.

        Run with all older application processes stopped. Dry-run is read-only;
        activation is explicit and resumable while metadata remains initializing.
        """
        marker = await self.meta.find_one({"_id": META_ID})
        if marker and marker.get("status") == "active":
            return {"status": "active", "coverage_start": marker.get("coverage_start"), "already_active": True}

        cursor = self.db.users.find({}, {
            "id": 1, "cramcoins": 1, "is_active": 1, "_id": 1,
            "balance_history_revision": 1, "balance_history_subject_key": 1,
        }).sort("_id", 1)
        users = await cursor.to_list(length=None)
        missing = []
        conflicts = []
        seen_user_ids = set()
        for user in users:
            user_id = user.get("id")
            if not user_id:
                conflicts.append("user document without internal id")
                continue
            if user_id in seen_user_ids:
                conflicts.append("duplicate internal user identifier")
                continue
            seen_user_ids.add(user_id)
            key = user.get("balance_history_subject_key") or subject_key(user_id)
            baseline = await self.baselines.find_one({"_id": key})
            if not baseline:
                missing.append(user_id)
            elif baseline.get("balance") != user.get("cramcoins", 0):
                conflicts.append(user_id)
        if dry_run:
            return {
                "status": marker.get("status") if marker else "not_started",
                "user_count": len(users),
                "missing_baselines": len(missing),
                "conflicts": conflicts,
                "would_activate": not conflicts and (not marker or marker.get("status") == "initializing"),
            }
        if not confirm:
            raise ValueError("Explicit confirmation is required to activate the baseline.")
        if conflicts:
            raise BalanceHistoryUnavailable("Baseline preflight found conflicting or malformed user data.")
        if marker and marker.get("status") not in {"initializing", "failed"}:
            raise BalanceHistoryUnavailable("Balance history metadata is in an unsupported state.")
        if not marker:
            try:
                await self.meta.insert_one({"_id": META_ID, "status": "initializing"})
            except DuplicateKeyError:
                marker = await self.meta.find_one({"_id": META_ID})
                if not marker or marker.get("status") != "initializing":
                    raise BalanceHistoryUnavailable("Baseline activation state changed concurrently.")
        elif marker.get("status") == "failed":
            await self.meta.update_one(
                {"_id": META_ID, "status": "failed"}, {"$set": {"status": "initializing"}}
            )

        # Per-user transactions keep each baseline and its revision initialization
        # atomic, and retries safely skip already-captured unchanged accounts.
        for user in users:
            user_id = user["id"]
            key = user.get("balance_history_subject_key") or subject_key(user_id)
            existing = await self.baselines.find_one({"_id": key})
            if existing:
                continue

            async def capture(session, account=user, account_key=key):
                fresh = await self.db.users.find_one({"_id": account["_id"], "id": account["id"]}, session=session)
                if not fresh or fresh.get("cramcoins", 0) != account.get("cramcoins", 0):
                    raise BalanceHistoryUnavailable("A user balance changed during baseline capture.")
                updated = await self.db.users.find_one_and_update(
                    {"_id": account["_id"], "id": account["id"], "balance_history_revision": {"$exists": False}},
                    {"$set": {"balance_history_revision": 0, "balance_history_subject_key": account_key},
                     "$currentDate": {"balance_history_at": True}},
                    projection={"balance_history_at": 1, "balance_history_revision": 1},
                    return_document=ReturnDocument.AFTER,
                    session=session,
                )
                if not updated:
                    fresh = await self.db.users.find_one({"_id": account["_id"]}, session=session)
                    if not fresh or fresh.get("balance_history_revision") != 0:
                        raise BalanceHistoryUnavailable("Existing user history state is inconsistent.")
                    captured_at = fresh.get("balance_history_at")
                else:
                    captured_at = updated["balance_history_at"]
                await self.baselines.insert_one({
                    "_id": account_key, "user_id": account["id"], "subject_key": account_key,
                    "balance": account.get("cramcoins", 0), "revision": 0,
                    "captured_at": captured_at, "is_active": bool(account.get("is_active", True)),
                    "mongo_id": account["_id"],
                }, session=session)

            await run_required_transaction(self.db, capture)

        # Verify the complete population again before coverage starts. This
        # catches accounts created by a legacy writer after the initial scan,
        # in addition to balance changes and missing baselines. Deployment
        # instructions still require all old application processes to stop.
        final_users = await self.db.users.find({}, {
            "id": 1, "cramcoins": 1, "_id": 1,
            "balance_history_revision": 1, "balance_history_subject_key": 1,
        }).to_list(length=None)
        initial_ids = {user.get("id") for user in users}
        final_ids = {user.get("id") for user in final_users}
        if initial_ids != final_ids or len(final_ids) != len(final_users):
            await self.meta.update_one({"_id": META_ID}, {"$set": {"status": "failed"}})
            raise BalanceHistoryUnavailable("Account population changed during baseline activation.")

        for user in final_users:
            key = user.get("balance_history_subject_key") or subject_key(user["id"])
            current = await self.db.users.find_one({"_id": user["_id"]}, {
                "cramcoins": 1, "balance_history_revision": 1, "balance_history_subject_key": 1,
            })
            baseline = await self.baselines.find_one({"_id": key})
            if (not current or not baseline or current.get("cramcoins", 0) != baseline.get("balance")
                    or current.get("balance_history_revision") != 0):
                await self.meta.update_one({"_id": META_ID}, {"$set": {"status": "failed"}})
                raise BalanceHistoryUnavailable("Baseline verification failed; tracking remains disabled.")

        active = await self.meta.find_one_and_update(
            {"_id": META_ID, "status": "initializing"},
            [{"$set": {"status": "active", "activated_at": "$$NOW", "coverage_start": "$$NOW"}}],
            return_document=ReturnDocument.AFTER,
        )
        if not active:
            raise BalanceHistoryUnavailable("Baseline activation could not be finalized.")
        return {"status": "active", "coverage_start": active.get("coverage_start"), "user_count": len(users)}

    async def record_population_change(self, *, session, user_id: str, event_id: str,
                                       is_active: bool, source_id: str,
                                       last_balance_revision: int | None = None) -> None:
        await self.require_active(session)
        await self.population.insert_one({
            "_id": event_id,
            "user_id": user_id,
            "subject_key": subject_key(user_id),
            "is_active": is_active,
            "source_id": source_id,
            "last_balance_revision": last_balance_revision,
        }, session=session)
        await self.population.update_one(
            {"_id": event_id}, {"$currentDate": {"occurred_at": True}}, session=session
        )

    async def reconstruct_balances(self, cutoff: datetime) -> list[dict]:
        """Reconstruct standings immediately before an exclusive UTC period end.

        BSON dates have millisecond precision. Any baseline, balance event, or
        population event stamped exactly at the cutoff is ambiguous relative
        to that boundary, so reconstruction fails closed instead of guessing.
        """
        if cutoff.tzinfo is None:
            raise ValueError("Historical cutoff must be timezone-aware.")
        cutoff = cutoff.astimezone(timezone.utc)
        meta = await self.require_active()
        coverage_start = meta.get("coverage_start")
        if not coverage_start or cutoff < _history_time(coverage_start, "coverage start"):
            raise BalanceHistoryUnavailable("Historical cutoff predates complete balance coverage.")

        baselines = await self.baselines.find({"captured_at": {"$lte": cutoff}}).to_list(length=None)
        rows = []
        for baseline in baselines:
            baseline_at = _history_time(baseline.get("captured_at"), "baseline")
            if baseline_at == cutoff:
                raise BalanceHistoryUnavailable(
                    "A user baseline falls on the period-end boundary; ranking is ambiguous."
                )
            if baseline_at > cutoff:
                continue
            key = baseline["subject_key"]
            events = await self.events.find({
                "subject_key": key,
                "revision": {"$gt": baseline.get("revision", 0)},
            }).sort("revision", 1).to_list(length=None)
            expected = baseline.get("revision", 0) + 1
            chain_balance = baseline["balance"]
            balance_at_cutoff = baseline["balance"]
            previous_event_at = baseline_at
            for event in events:
                if event.get("revision") != expected:
                    raise BalanceHistoryUnavailable("Balance event revision sequence contains a gap.")
                if (event.get("before_balance") != chain_balance
                        or event.get("after_balance", -1) - event.get("before_balance", 0) != event.get("delta")):
                    raise BalanceHistoryUnavailable("Balance event chain is inconsistent.")
                chain_balance = event["after_balance"]
                occurred_at = _history_time(event.get("occurred_at"), "balance event")
                if occurred_at < previous_event_at:
                    raise BalanceHistoryUnavailable("Balance event timestamps are out of revision order.")
                previous_event_at = occurred_at
                if occurred_at == cutoff:
                    raise BalanceHistoryUnavailable(
                        "A balance event falls on the period-end boundary; ranking is ambiguous."
                    )
                if occurred_at < cutoff:
                    balance_at_cutoff = chain_balance
                expected += 1

            # Check that no post-cutoff revision has been silently omitted from
            # the eligible revision range. The user's current revision bounds
            # what must be accounted for; events after cutoff are excluded.
            latest = await self.db.users.find_one(
                {"balance_history_subject_key": key}, {"balance_history_revision": 1}
            )
            population = await self.population.find({
                "subject_key": key,
            }).sort("occurred_at", 1).to_list(length=None)
            last_population = population[-1] if population else None
            expected_revision = (
                latest.get("balance_history_revision", 0) if latest
                else (last_population or {}).get("last_balance_revision")
            )
            if expected_revision is None or expected - 1 != expected_revision:
                raise BalanceHistoryUnavailable("Balance event history does not cover every recorded revision.")
            active = bool(baseline.get("is_active", True))
            previous_population_at = baseline_at
            for change in population:
                occurred_at = _history_time(change.get("occurred_at"), "population event")
                if occurred_at < previous_population_at:
                    raise BalanceHistoryUnavailable("Account-eligibility event timestamps are out of order.")
                previous_population_at = occurred_at
                if occurred_at == cutoff:
                    raise BalanceHistoryUnavailable(
                        "An account-eligibility event falls on the period-end boundary; ranking is ambiguous."
                    )
                if occurred_at < cutoff:
                    active = bool(change["is_active"])
            if active:
                rows.append({
                    "user_id": baseline.get("user_id"),
                    "subject_key": key,
                    "balance": balance_at_cutoff,
                    "mongo_id": baseline.get("mongo_id"),
                })

        current_cursor = self.db.users.find({"is_active": True}, {"id": 1, "balance_history_subject_key": 1})
        for current in await current_cursor.to_list(length=None):
            key = current.get("balance_history_subject_key") or subject_key(current["id"])
            baseline = await self.baselines.find_one({"_id": key})
            if not baseline:
                raise BalanceHistoryUnavailable("An active account is missing its baseline.")
            baseline_at = _history_time(baseline.get("captured_at"), "baseline")
            if baseline_at < cutoff and key not in {row["subject_key"] for row in rows}:
                raise BalanceHistoryUnavailable("An active account is missing from the historical ranking.")
        return rows


async def get_balance_history_service():
    from database.db import get_database
    return BalanceHistoryService(await get_database())


async def run_required_transaction(db, callback):
    client = getattr(db, "client", None)
    if client is None:
        raise BalanceHistoryUnavailable("Balance history requires MongoDB transaction support.")
    session = await client.start_session()
    async with session:
        return await session.with_transaction(callback)
