"""Scheduled lifetime-leaderboard rewards and atomic claims."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from utils.progression import progression_award_state
from services.user_service import UserService
from services.balance_history_service import (
    ALGORITHM_VERSION, META_ID, BalanceHistoryService, BalanceHistoryUnavailable,
    RANKING_COLLECTION, subject_key,
)

logger = logging.getLogger(__name__)
REWARD_COLLECTION = "leaderboard_rewards"
PERIOD_COLLECTION = "leaderboard_reward_periods"
MAX_CLAIM = 100
MAX_BALANCE = 9_223_372_036_854_775_807


def reward_timezone() -> ZoneInfo:
    name = os.environ.get("LEADERBOARD_REWARD_TIMEZONE", "Asia/Kolkata").strip()
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise RuntimeError("LEADERBOARD_REWARD_TIMEZONE is invalid") from None


def reward_amount(rank: int, multiplier: int = 1) -> int:
    if rank < 1:
        return 0
    if rank == 1:
        base = 1000
    elif rank == 2:
        base = 750
    elif rank == 3:
        base = 500
    elif rank <= 10:
        base = 350
    elif rank <= 25:
        base = 250
    elif rank <= 50:
        base = 200
    elif rank <= 100:
        base = 150
    else:
        base = 0
    return base * multiplier


def _local_midnight(year: int, month: int, day: int, zone: ZoneInfo) -> datetime:
    return datetime(year, month, day, tzinfo=zone)


def _period_end(kind: str, start: datetime) -> datetime:
    if kind == "weekly":
        return start + timedelta(days=7)
    # Monthly and yearly cycles are exact elapsed durations anchored at the
    # original local midnight, not calendar-month/calendar-year arithmetic.
    utc_start = start.astimezone(timezone.utc)
    return (utc_start + timedelta(days=30 if kind == "monthly" else 365)).astimezone(start.tzinfo)


def completed_periods(now: datetime, zone: ZoneInfo | None = None) -> list[dict]:
    """Return completed period windows from the mandated anchor dates."""
    zone = zone or reward_timezone()
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now_utc = now.astimezone(timezone.utc)
    windows = []

    weekly_start = _local_midnight(2026, 12, 17, zone)
    while True:
        end = _period_end("weekly", weekly_start)
        if end.astimezone(timezone.utc) > now_utc:
            break
        windows.append(_window("weekly", weekly_start, end, 1))
        weekly_start = end

    for kind, length, multiplier in (("monthly", 30, 4), ("yearly", 365, 100)):
        start = _local_midnight(2027, 1, 1, zone)
        while True:
            end = _period_end(kind, start)
            if end.astimezone(timezone.utc) > now_utc:
                break
            windows.append(_window(kind, start, end, multiplier))
            start = end
    return sorted(windows, key=lambda item: (item["end"], item["type"]))


def next_period_close(now: datetime, zone: ZoneInfo | None = None) -> datetime:
    """Return the next scheduled close among weekly, monthly and yearly windows."""
    zone = zone or reward_timezone()
    now_utc = now.astimezone(timezone.utc)
    candidates = []
    start = _local_midnight(2026, 12, 17, zone)
    while True:
        end = _period_end("weekly", start).astimezone(timezone.utc)
        if end > now_utc:
            candidates.append(end)
            break
        start += timedelta(days=7)
    for kind in ("monthly", "yearly"):
        start = _local_midnight(2027, 1, 1, zone)
        while True:
            end = _period_end(kind, start).astimezone(timezone.utc)
            if end > now_utc:
                candidates.append(end)
                break
            start = end.astimezone(zone)
    return min(candidates)


def _window(kind: str, start: datetime, end: datetime, multiplier: int) -> dict:
    start_utc, end_utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    period_key = f"{kind}:{start_utc.isoformat()}"
    return {
        "_id": period_key,
        "type": kind,
        "start": start_utc,
        "end": end_utc,
        "multiplier": multiplier,
    }


class LeaderboardRewardService:
    def __init__(self, db):
        self.db = db
        self.users = db.users
        self.rewards = db[REWARD_COLLECTION]
        self.periods = db[PERIOD_COLLECTION]
        self.rankings = db[RANKING_COLLECTION]
        self.claim_ledger = db["quest_reward_ledger"]
        self.leaderboard = UserService(db).get_leaderboard

    async def _rank_snapshot(self, session=None) -> list[dict]:
        # Deliberately reuse the public leaderboard query/order/rank numbering.
        # It assigns sequential ordinal ranks after sorting active users by
        # current spendable Cramcoins, exactly as the existing endpoint does.
        entries = await self.leaderboard(limit=MAX_CLAIM, skip=0, session=session)
        return [entry.dict() if hasattr(entry, "dict") else dict(entry) for entry in entries]

    async def process_completed_periods(self, now: datetime | None = None, *, scheduled_close: bool = False) -> dict:
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        windows = completed_periods(now)
        generated = []
        failed = []
        for window in windows:
            state = await self._process_period(window, now, scheduled_close=scheduled_close)
            if state == "generated":
                generated.append(window["_id"])
            elif state == "failed":
                record = await self.periods.find_one({"_id": window["_id"]}) or {}
                failed.append({
                    "period_id": window["_id"],
                    "period_type": window["type"],
                    "period_start": window["start"],
                    "period_end": window["end"],
                    "reason": record.get("failure_reason", "Historical ranking could not be established."),
                    "failed_at": record.get("failed_at"),
                })
        return {"generated_periods": generated, "failed_periods": failed}

    async def _process_period(self, window: dict, now: datetime, *, scheduled_close: bool = False) -> str:
        existing = await self.periods.find_one({"_id": window["_id"]})
        if existing and existing.get("status") == "completed":
            return "generated"
        if not existing:
            try:
                await self.periods.insert_one({**window, "status": "processing", "attempts": 0})
            except DuplicateKeyError:
                pass
        await self.periods.update_one(
            {"_id": window["_id"], "status": {"$ne": "completed"}},
            {"$set": {"status": "processing", "last_attempt_at": now}, "$inc": {"attempts": 1}},
        )
        try:
            balances = await BalanceHistoryService(self.db).reconstruct_balances(window["end"])
            balances.sort(key=lambda row: (-row["balance"], row.get("mongo_id")))
            snapshot_at = datetime.now(timezone.utc)
            snapshot_ids = []
            reward_docs = []
            for rank, row in enumerate(balances, 1):
                user_id = row.get("user_id")
                if not user_id:
                    # A deleted user is represented by its anonymous tombstone.
                    user_id = row["subject_key"]
                snapshot_id = hashlib.sha256(f"{window['_id']}:{row['subject_key']}".encode()).hexdigest()
                snapshot = {
                    "_id": snapshot_id,
                    "period_id": window["_id"],
                    "period_type": window["type"],
                    "period_start": window["start"],
                    "period_end": window["end"],
                    "cutoff_at": window["end"],
                    # Keep immutable standings useful after account deletion
                    # without retaining the account's internal identifier.
                    "user_id": row["subject_key"],
                    "subject_key": row["subject_key"],
                    "balance": row["balance"],
                    "rank": rank,
                    "algorithm_version": ALGORITHM_VERSION,
                    "snapshot_created_at": snapshot_at,
                }
                existing_snapshot = await self.rankings.find_one({"_id": snapshot_id})
                if existing_snapshot:
                    if any(existing_snapshot.get(k) != snapshot.get(k) for k in (
                        "period_id", "user_id", "subject_key", "balance", "rank", "algorithm_version"
                    )):
                        raise BalanceHistoryUnavailable("An existing immutable ranking snapshot conflicts with reconstruction.")
                else:
                    try:
                        await self.rankings.insert_one(snapshot)
                    except DuplicateKeyError:
                        existing_snapshot = await self.rankings.find_one({"_id": snapshot_id})
                        if not existing_snapshot or any(existing_snapshot.get(k) != snapshot.get(k) for k in (
                            "period_id", "user_id", "subject_key", "balance", "rank", "algorithm_version"
                        )):
                            raise BalanceHistoryUnavailable("Concurrent ranking snapshot creation conflicted.") from None
                snapshot_ids.append(snapshot_id)
                base = reward_amount(rank)
                amount = base * window["multiplier"]
                if amount > 0 and not user_id.startswith("deleted:"):
                    reward_id = f"{window['_id']}:{hashlib.sha256(row['subject_key'].encode()).hexdigest()}"
                    reward_docs.append({
                        "_id": reward_id,
                        "user_id": user_id,
                        "period_type": window["type"],
                        "period_start": window["start"],
                        "period_end": window["end"],
                        "final_rank": rank,
                        "base_reward": base,
                        "multiplier": window["multiplier"],
                        "amount": amount,
                        "status": "unclaimed",
                        # The reward record is also the user's durable inbox
                        # notification; deterministic reward IDs deduplicate it.
                        "read_at": None,
                        "created_at": snapshot_at,
                        "ranking_snapshot_id": snapshot_id,
                    })

            async def finalize(session):
                state = await self.periods.find_one({"_id": window["_id"]}, session=session)
                if state and state.get("status") == "completed":
                    return "generated"
                for doc in reward_docs:
                    prior = await self.rewards.find_one({"_id": doc["_id"]}, session=session)
                    if prior:
                        if any(prior.get(k) != doc.get(k) for k in ("user_id", "amount", "final_rank", "ranking_snapshot_id")):
                            raise BalanceHistoryUnavailable("An existing reward conflicts with the historical ranking.")
                    else:
                        await self.rewards.insert_one(doc, session=session)
                changed = await self.periods.update_one(
                    {"_id": window["_id"], "status": {"$ne": "completed"}},
                    {"$set": {
                        "status": "completed", "snapshot_at": snapshot_at,
                        "snapshot_count": len(snapshot_ids), "reward_count": len(reward_docs),
                        "algorithm_version": ALGORITHM_VERSION,
                    }, "$unset": {"failure_reason": "", "failed_at": ""}},
                    session=session,
                )
                if getattr(changed, "matched_count", 0) != 1:
                    raise BalanceHistoryUnavailable("Reward period finalization lost a concurrent update.")
                return "generated"

            session = await self.db.client.start_session()
            async with session:
                return await session.with_transaction(finalize)
        except Exception as error:
            reason = str(error) if isinstance(error, BalanceHistoryUnavailable) else f"Historical processing failed ({type(error).__name__})."
            await self.periods.update_one(
                {"_id": window["_id"], "status": {"$ne": "completed"}},
                {"$set": {"status": "failed", "failure_reason": reason, "failed_at": datetime.now(timezone.utc)}},
            )
            logger.error("Leaderboard reward period processing failed: %s (%s)", window["_id"], type(error).__name__)
            return "failed"

    async def list_my_rewards(self, user_id: str, limit: int = 50, skip: int = 0) -> dict:
        limit = max(1, min(int(limit), 100))
        skip = max(0, int(skip))
        query = {"user_id": user_id}
        cursor = self.rewards.find(query).sort("created_at", -1).skip(skip).limit(limit)
        items = await cursor.to_list(length=limit)
        total = await self.rewards.count_documents(query)
        unread_count = await self.rewards.count_documents({"user_id": user_id, "read_at": None})
        return {
            "items": [self._public_reward(item) for item in items],
            "limit": limit, "skip": skip, "total": total, "unread_count": unread_count,
        }

    @staticmethod
    def _public_reward(reward: dict) -> dict:
        return {
            "reward_id": reward.get("_id"),
            "period_type": reward.get("period_type"),
            "period_start": reward.get("period_start"),
            "period_end": reward.get("period_end"),
            "final_rank": reward.get("final_rank"),
            "base_reward": reward.get("base_reward"),
            "multiplier": reward.get("multiplier"),
            "amount": reward.get("amount"),
            "status": reward.get("status"),
            "issued_at": reward.get("created_at"),
            "claimed_at": reward.get("claimed_at"),
            "read_at": reward.get("read_at"),
            "balance_after_claim": reward.get("balance_after_claim"),
        }

    async def get_my_reward(self, user_id: str, reward_id: str) -> dict:
        reward = await self.rewards.find_one({"_id": reward_id, "user_id": user_id})
        if not reward:
            raise HTTPException(status_code=404, detail="Leaderboard reward not found.")
        return self._public_reward(reward)

    async def mark_my_reward_read(self, user_id: str, reward_id: str) -> dict:
        result = await self.rewards.update_one(
            {"_id": reward_id, "user_id": user_id, "read_at": None},
            {"$currentDate": {"read_at": True}},
        )
        if getattr(result, "matched_count", 0) != 1 and not await self.rewards.find_one(
            {"_id": reward_id, "user_id": user_id}
        ):
            raise HTTPException(status_code=404, detail="Leaderboard reward not found.")
        return await self.get_my_reward(user_id, reward_id)

    async def list_period_leaderboard(
        self, user_id: str, period_type: str, limit: int = 50, skip: int = 0,
    ) -> dict:
        if period_type not in {"weekly", "monthly", "yearly"}:
            raise HTTPException(status_code=422, detail="Unsupported leaderboard period.")
        limit = max(1, min(int(limit), 100))
        skip = max(0, int(skip))
        completed = await self.periods.find({"type": period_type, "status": "completed"}).sort("end", -1).limit(1).to_list(length=1)
        if not completed:
            return {
                "period_type": period_type, "period": None, "items": [], "total": 0,
                "current_user_position": None,
            }

        period = completed[0]
        query = {"period_id": period["_id"]}
        snapshots = await self.rankings.find(query).sort("rank", 1).skip(skip).limit(limit).to_list(length=limit)
        total = await self.rankings.count_documents(query)
        own_subject = subject_key(user_id)
        own_snapshot = await self.rankings.find_one({**query, "subject_key": own_subject})
        subjects = [row.get("subject_key") for row in snapshots if row.get("subject_key")]
        if own_snapshot and own_snapshot.get("subject_key") not in subjects:
            subjects.append(own_snapshot["subject_key"])
        users_by_subject = {}
        if subjects:
            cursor = self.users.find(
                {"balance_history_subject_key": {"$in": subjects}},
                {"balance_history_subject_key": 1, "in_game_name": 1, "profile_picture_url": 1},
            )
            users_by_subject = {
                row.get("balance_history_subject_key"): row
                for row in await cursor.to_list(length=len(subjects))
            }

        def public_row(snapshot: dict) -> dict:
            subject = snapshot.get("subject_key")
            profile = users_by_subject.get(subject, {})
            return {
                "rank": snapshot.get("rank"),
                "username": profile.get("in_game_name") or "Deleted learner",
                "profile_picture_url": profile.get("profile_picture_url"),
                "cramcoins": snapshot.get("balance"),
                "is_current_user": subject == own_subject,
            }

        return {
            "period_type": period_type,
            "period": {
                "start": period.get("start"), "end": period.get("end"),
                "cutoff_at": own_snapshot.get("cutoff_at") if own_snapshot else period.get("end"),
                "algorithm_version": period.get("algorithm_version"),
            },
            "items": [public_row(row) for row in snapshots],
            "total": total,
            "current_user_position": public_row(own_snapshot) if own_snapshot else None,
        }

    async def claim(self, user_id: str, reward_id: str) -> dict:
        async def apply(session):
            reward = await self.rewards.find_one({"_id": reward_id, "user_id": user_id}, session=session)
            if not reward:
                raise HTTPException(status_code=404, detail="Leaderboard reward not found.")
            if reward.get("status") == "claimed":
                return {
                    "reward_id": reward_id,
                    "amount": reward["amount"],
                    "balance": reward.get("balance_after_claim"),
                    "claimed_at": reward.get("claimed_at"),
                    "already_claimed": True,
                }
            if reward.get("status") != "unclaimed":
                raise HTTPException(status_code=409, detail="Leaderboard reward is not available to claim.")

            user = await self.users.find_one({"id": user_id, "is_active": True}, session=session)
            if not user:
                raise HTTPException(status_code=404, detail="Active user not found.")
            amount = reward.get("amount")
            balance = user.get("cramcoins", 0)
            if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
                raise HTTPException(status_code=503, detail="Reward amount is invalid.")
            if not isinstance(balance, int) or isinstance(balance, bool) or balance < 0 or balance + amount > MAX_BALANCE:
                raise HTTPException(status_code=409, detail="Reward cannot be applied to the current balance.")

            claim_key = f"leaderboard-reward:{reward_id}"
            claimed_at = datetime.now(timezone.utc)
            await self.claim_ledger.insert_one({
                "_id": claim_key,
                "user_id": user_id,
                "date": reward["period_start"].date().isoformat(),
                "kind": f"leaderboard_{reward['period_type']}",
                "amount": amount,
                "previous_balance": balance,
                "resulting_balance": balance + amount,
                "created_at": claimed_at,
                "applied": True,
                "applied_at": claimed_at,
                "claim_recorded": True,
                "claim_recorded_at": claimed_at,
                "reward_id": reward_id,
                "source": "leaderboard_reward",
            }, session=session)

            progression = progression_award_state(user, amount)
            history = await BalanceHistoryService(self.db).apply_balance_change(
                session=session,
                user_id=user_id,
                event_id=f"leaderboard-reward-claim:{reward_id}",
                event_type="leaderboard_reward_claim",
                source_id=reward_id,
                delta=amount,
                extra_update={
                    "$inc": {"level_progression_points": amount},
                    "$set": {
                        "level": progression["level"],
                        "level_baseline": progression["level_baseline"],
                        "level_baseline_points": progression["level_baseline_points"],
                        "updated_at": claimed_at,
                    },
                },
            )
            updated = history.get("user")
            if updated is None:
                updated = await self.users.find_one({"id": user_id}, {"cramcoins": 1}, session=session)
            new_balance = updated["cramcoins"]
            changed = await self.rewards.update_one(
                {"_id": reward_id, "user_id": user_id, "status": "unclaimed"},
                {"$set": {"status": "claimed", "claimed_at": claimed_at,
                          "balance_after_claim": new_balance, "read_at": claimed_at}},
                session=session,
            )
            if getattr(changed, "matched_count", 0) != 1:
                raise HTTPException(status_code=409, detail="Reward claim changed concurrently.")
            return {"reward_id": reward_id, "amount": amount, "balance": new_balance,
                    "claimed_at": claimed_at, "already_claimed": False}

        client = getattr(self.db, "client", None)
        if client is None:
            raise HTTPException(status_code=503, detail="Reward claims require transactional database support.")
        try:
            session = await client.start_session()
            async with session:
                return await session.with_transaction(apply)
        except HTTPException:
            raise
        except DuplicateKeyError:
            # A concurrent committed claim has a unique ledger key. Read the
            # owned reward's committed state, without repeating a credit.
            claimed = await self.rewards.find_one({"_id": reward_id, "user_id": user_id, "status": "claimed"})
            if claimed:
                return {"reward_id": reward_id, "amount": claimed["amount"],
                        "balance": claimed.get("balance_after_claim"),
                        "claimed_at": claimed.get("claimed_at"), "already_claimed": True}
            raise HTTPException(status_code=503, detail="Reward claim could not be confirmed.") from None
        except Exception as error:
            logger.error("Leaderboard reward claim failed (%s)", type(error).__name__)
            try:
                claimed = await self.rewards.find_one({"_id": reward_id, "user_id": user_id, "status": "claimed"})
            except Exception:
                claimed = None
            if claimed:
                return {"reward_id": reward_id, "amount": claimed["amount"],
                        "balance": claimed.get("balance_after_claim"),
                        "claimed_at": claimed.get("claimed_at"), "already_claimed": True}
            raise HTTPException(status_code=503, detail="Reward claim could not be confirmed. Retry the same reward.") from None


async def get_leaderboard_reward_service() -> LeaderboardRewardService:
    from database.db import get_database
    return LeaderboardRewardService(await get_database())


async def reward_worker(stop_event: asyncio.Event, interval_seconds: float = 1.0) -> None:
    """Process closed periods from historical balances, including after downtime."""
    while not stop_event.is_set():
        try:
            from database.db import get_database
            db = await get_database()
            history_marker = await db["balance_history_meta"].find_one(
                {"_id": META_ID, "status": "active"}
            )
            if not history_marker:
                logger.warning("Leaderboard reward worker is waiting for active balance-history coverage")
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
                except asyncio.TimeoutError:
                    pass
                continue

            service = LeaderboardRewardService(db)
            # Startup catches up closed periods using the immutable balance log.
            # Missing or inconsistent coverage is recorded as a retryable failure.
            await service.process_completed_periods()
            now = datetime.now(timezone.utc)
            close_at = next_period_close(now)
            delay = max(0.0, (close_at - now).total_seconds())
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
            if stop_event.is_set():
                break
            service = LeaderboardRewardService(await get_database())
            await service.process_completed_periods(now=datetime.now(timezone.utc), scheduled_close=True)
        except asyncio.TimeoutError:
            continue
        except Exception as error:
            logger.error("Leaderboard reward processing failed (%s)", type(error).__name__)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                pass
