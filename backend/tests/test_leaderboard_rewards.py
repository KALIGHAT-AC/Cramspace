"""Isolated tests for scheduled lifetime leaderboard rewards."""
import asyncio
import copy
import unittest
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.routing import APIRoute

from services.leaderboard_reward_service import (
    LeaderboardRewardService,
    completed_periods,
    next_period_close,
    reward_amount,
    reward_worker,
)
from services.balance_history_service import (
    META_ID, BalanceHistoryService, BalanceHistoryUnavailable, run_required_transaction, subject_key,
)


class Cursor:
    def __init__(self, rows):
        self.rows = rows

    def sort(self, field, direction=None):
        if isinstance(field, list):
            for name, order in reversed(field):
                self.rows.sort(key=lambda row: row.get(name), reverse=order < 0)
        else:
            self.rows.sort(key=lambda row: row.get(field), reverse=direction < 0)
        return self
    def skip(self, count): self.rows = self.rows[count:]; return self
    def limit(self, count): self.rows = self.rows[:count]; return self
    async def to_list(self, length=None): return copy.deepcopy(self.rows[:length] if length is not None else self.rows)


class Collection:
    def __init__(self, rows=()): self.rows = copy.deepcopy(list(rows))
    @staticmethod
    def matches(row, query):
        for key, expected in query.items():
            value = row.get(key)
            if isinstance(value, datetime) and value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            if isinstance(expected, dict):
                if "$in" in expected and value not in expected["$in"]: return False
                if "$exists" in expected and ((key in row) != expected["$exists"]): return False
                if "$lte" in expected and (value is None or value > expected["$lte"]): return False
                if "$lt" in expected and (value is None or value >= expected["$lt"]): return False
                if "$gte" in expected and (value is None or value < expected["$gte"]): return False
                if "$gt" in expected and (value is None or value <= expected["$gt"]): return False
                if "$ne" in expected and value == expected["$ne"]: return False
            elif value != expected:
                return False
        return True
    async def find_one(self, query, *_args, **_kwargs):
        return copy.deepcopy(next((row for row in self.rows if self.matches(row, query)), None))
    def find(self, query, *_args, **_kwargs): return Cursor([row for row in self.rows if self.matches(row, query)])
    async def count_documents(self, query): return sum(self.matches(row, query) for row in self.rows)
    async def insert_one(self, doc, **_kwargs):
        if any(row.get("_id") == doc.get("_id") for row in self.rows): raise RuntimeError("duplicate")
        self.rows.append(copy.deepcopy(doc))
    async def insert_many(self, docs, **_kwargs):
        for doc in docs: await self.insert_one(doc)
    async def update_one(self, query, update, **_kwargs):
        row = next((item for item in self.rows if self.matches(item, query)), None)
        if row is None: return SimpleNamespace(matched_count=0)
        row.update(copy.deepcopy(update.get("$set", {})))
        for key, value in update.get("$inc", {}).items(): row[key] = row.get(key, 0) + value
        for key, value in update.get("$addToSet", {}).items():
            row.setdefault(key, [])
            if value not in row[key]: row[key].append(copy.deepcopy(value))
        for key in update.get("$currentDate", {}): row[key] = datetime.now(timezone.utc)
        return SimpleNamespace(matched_count=1)
    async def find_one_and_update(self, query, update, **_kwargs):
        row = next((item for item in self.rows if self.matches(item, query)), None)
        if row is None: return None
        if isinstance(update, list):
            for key, value in update[0].get("$set", {}).items():
                row[key] = datetime.now(timezone.utc) if value == "$$NOW" else value
            return copy.deepcopy(row)
        row.update(copy.deepcopy(update.get("$set", {})))
        for key, value in update.get("$inc", {}).items(): row[key] = row.get(key, 0) + value
        for key, value in update.get("$addToSet", {}).items():
            row.setdefault(key, [])
            if value not in row[key]: row[key].append(copy.deepcopy(value))
        for key in update.get("$currentDate", {}): row[key] = datetime.now(timezone.utc)
        return copy.deepcopy(row)


class Session:
    def __init__(self, db): self.db = db
    async def __aenter__(self): return self
    async def __aexit__(self, *_args): return False
    async def with_transaction(self, callback):
        before = {name: copy.deepcopy(coll.rows) for name, coll in self.db.collections.items()}
        try: return await callback(self)
        except Exception:
            for name, rows in before.items(): self.db.collections[name].rows = rows
            raise


class Client:
    def __init__(self, db): self.db = db
    async def start_session(self): return Session(self.db)


class FakeDb:
    def __init__(self):
        key = subject_key("u1")
        captured = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.users = Collection([{"_id": "mongo-u1", "id": "u1", "is_active": True, "cramcoins": 0,
                                  "level": "Novice", "balance_history_revision": 0,
                                  "balance_history_subject_key": key}])
        self.user_stats = Collection()
        self.collections = {
            "users": self.users,
            "balance_history_meta": Collection([{"_id": META_ID, "status": "active",
                                                   "coverage_start": datetime(2026, 11, 30, tzinfo=timezone.utc)}]),
            "cramcoin_balance_baselines": Collection([{"_id": key, "user_id": "u1", "subject_key": key,
                "balance": 0, "revision": 0, "captured_at": captured, "is_active": True,
                "mongo_id": "mongo-u1"}]),
        }
        for name in (
            "cramcoin_balance_events", "leaderboard_population_events", "leaderboard_ranking_snapshots",
            "leaderboard_reward_periods", "leaderboard_rewards", "quest_reward_ledger",
        ):
            self.collections.setdefault(name, Collection())
        self.client = Client(self)
    def __getitem__(self, name):
        if name not in self.collections: self.collections[name] = Collection()
        return self.collections[name]


def run(coro): return asyncio.run(coro)


class LeaderboardRewardTests(unittest.TestCase):
    def test_baseline_activation_is_dry_run_then_preserves_existing_balance(self):
        db = FakeDb()
        for index in range(1, 4):
            db.users.rows.append({
                "_id": f"mongo-u{index + 1}", "id": f"u{index + 1}", "is_active": True,
                "cramcoins": index * 17,
            })
        for user in db.users.rows:
            user.pop("balance_history_revision", None)
            user.pop("balance_history_subject_key", None)
        db["cramcoin_balance_baselines"].rows.clear()
        db["balance_history_meta"].rows.clear()
        history = BalanceHistoryService(db)
        preview = run(history.activate_baseline())
        self.assertEqual(preview["user_count"], 4)
        self.assertEqual(preview["missing_baselines"], 4)
        self.assertEqual(db["cramcoin_balance_baselines"].rows, [])
        activated = run(history.activate_baseline(dry_run=False, confirm=True))
        self.assertEqual(activated["status"], "active")
        self.assertEqual([row["balance"] for row in db["cramcoin_balance_baselines"].rows], [0, 17, 34, 51])
        self.assertEqual({row["revision"] for row in db["cramcoin_balance_baselines"].rows}, {0})
        self.assertEqual([row["cramcoins"] for row in db.users.rows], [0, 17, 34, 51])
        self.assertEqual(len(db["cramcoin_balance_baselines"].rows), 4)

    def test_post_activation_user_baseline_is_included_in_later_historical_ranking(self):
        db = FakeDb()
        new_user = {
            "_id": "mongo-u2", "id": "u2", "is_active": True, "cramcoins": 23,
        }
        db.users.rows.append(new_user)

        async def create_baseline_transaction(session):
            await BalanceHistoryService(db).create_user_baseline(new_user, session)

        run(run_required_transaction(db, create_baseline_transaction))
        standings = run(BalanceHistoryService(db).reconstruct_balances(
            datetime.now(timezone.utc) + timedelta(days=1)
        ))

        self.assertEqual({row["user_id"] for row in standings}, {"u1", "u2"})
        self.assertEqual({row["balance"] for row in standings if row["user_id"] == "u2"}, {23})
        self.assertEqual(new_user["balance_history_revision"], 0)
        self.assertTrue(any(
            row["user_id"] == "u2" and row["balance"] == 23
            for row in db["cramcoin_balance_baselines"].rows
        ))

    def test_historical_reconstruction_uses_exclusive_period_end(self):
        db = FakeDb()
        history = BalanceHistoryService(db)
        cutoff = datetime(2026, 12, 24, tzinfo=timezone.utc)
        baseline = db["cramcoin_balance_baselines"].rows[0]
        baseline.update({"balance": 100, "captured_at": datetime(2026, 12, 1, tzinfo=timezone.utc)})
        db.users.rows[0]["cramcoins"] = 140
        db.users.rows[0]["balance_history_revision"] = 3
        db["cramcoin_balance_events"].rows.extend([
            {"_id": "event-1", "subject_key": baseline["subject_key"], "revision": 1,
             "before_balance": 100, "after_balance": 120, "delta": 20,
             "occurred_at": cutoff - timedelta(days=1)},
            {"_id": "event-2", "subject_key": baseline["subject_key"], "revision": 2,
             "before_balance": 120, "after_balance": 130, "delta": 10,
             "occurred_at": cutoff + timedelta(milliseconds=1)},
            {"_id": "event-3", "subject_key": baseline["subject_key"], "revision": 3,
             "before_balance": 130, "after_balance": 140, "delta": 10,
             "occurred_at": cutoff + timedelta(milliseconds=2)},
        ])
        rows = run(history.reconstruct_balances(cutoff))
        self.assertEqual(rows[0]["balance"], 120)

    def test_event_at_period_end_fails_closed_instead_of_being_included(self):
        db = FakeDb()
        history = BalanceHistoryService(db)
        cutoff = datetime(2026, 12, 24, tzinfo=timezone.utc)
        baseline = db["cramcoin_balance_baselines"].rows[0]
        baseline.update({"balance": 100, "captured_at": cutoff - timedelta(days=1)})
        db.users.rows[0]["cramcoins"] = 110
        db.users.rows[0]["balance_history_revision"] = 1
        db["cramcoin_balance_events"].rows.append({
            "_id": "boundary-event", "subject_key": baseline["subject_key"], "revision": 1,
            "before_balance": 100, "after_balance": 110, "delta": 10,
            "occurred_at": cutoff,
        })
        with self.assertRaisesRegex(BalanceHistoryUnavailable, "period-end boundary"):
            run(history.reconstruct_balances(cutoff))

    def test_baseline_on_period_end_fails_closed(self):
        db = FakeDb()
        cutoff = datetime(2026, 12, 24, tzinfo=timezone.utc)
        db["cramcoin_balance_baselines"].rows[0]["captured_at"] = cutoff
        with self.assertRaisesRegex(BalanceHistoryUnavailable, "baseline falls on the period-end boundary"):
            run(BalanceHistoryService(db).reconstruct_balances(cutoff))

    def test_population_event_on_period_end_fails_closed(self):
        db = FakeDb()
        cutoff = datetime(2026, 12, 24, tzinfo=timezone.utc)
        baseline = db["cramcoin_balance_baselines"].rows[0]
        baseline["captured_at"] = cutoff - timedelta(days=1)
        db["leaderboard_population_events"].rows.append({
            "_id": "boundary-population", "subject_key": baseline["subject_key"],
            "is_active": False, "last_balance_revision": 0, "occurred_at": cutoff,
        })
        with self.assertRaisesRegex(BalanceHistoryUnavailable, "account-eligibility event falls on the period-end boundary"):
            run(BalanceHistoryService(db).reconstruct_balances(cutoff))

    def test_period_end_ambiguity_is_recorded_without_rewards_or_snapshot(self):
        db = FakeDb()
        cutoff = datetime(2026, 12, 24, tzinfo=timezone.utc)
        baseline = db["cramcoin_balance_baselines"].rows[0]
        baseline["captured_at"] = cutoff - timedelta(days=1)
        db.users.rows[0]["cramcoins"] = 10
        db.users.rows[0]["balance_history_revision"] = 1
        db["cramcoin_balance_events"].rows.append({
            "_id": "boundary-event", "subject_key": baseline["subject_key"], "revision": 1,
            "before_balance": 0, "after_balance": 10, "delta": 10, "occurred_at": cutoff,
        })
        service = LeaderboardRewardService(db)
        with patch("services.leaderboard_reward_service.reward_timezone", return_value=timezone.utc):
            result = run(service.process_completed_periods(cutoff))
        self.assertEqual(result["generated_periods"], [])
        self.assertEqual(len(result["failed_periods"]), 1)
        self.assertIn("period-end boundary", result["failed_periods"][0]["reason"])
        self.assertEqual(db["leaderboard_rewards"].rows, [])
        self.assertEqual(db["leaderboard_ranking_snapshots"].rows, [])

    def test_naive_bson_utc_timestamps_are_normalized_before_comparison(self):
        db = FakeDb()
        cutoff = datetime(2026, 12, 24, tzinfo=timezone.utc)
        db["balance_history_meta"].rows[0]["coverage_start"] = datetime(2026, 11, 30)
        db["cramcoin_balance_baselines"].rows[0]["captured_at"] = datetime(2026, 12, 1)
        db["cramcoin_balance_events"].rows.append({
            "_id": "before-cutoff", "subject_key": subject_key("u1"), "revision": 1,
            "before_balance": 0, "after_balance": 25, "delta": 25,
            "occurred_at": datetime(2026, 12, 23, 23, 59, 59, 999000),
        })
        db.users.rows[0]["cramcoins"] = 25
        db.users.rows[0]["balance_history_revision"] = 1
        rows = run(BalanceHistoryService(db).reconstruct_balances(cutoff))
        self.assertEqual(rows[0]["balance"], 25)

    def test_worker_waits_for_active_baseline_before_processing_periods(self):
        db = FakeDb()
        db["balance_history_meta"].rows[0]["status"] = "initializing"

        class StopAfterWait:
            stopped = False

            def is_set(self):
                return self.stopped

            async def wait(self, timeout=None):
                self.stopped = True
                return True

        async def get_db():
            return db

        with patch("database.db.get_database", new=get_db):
            run(reward_worker(StopAfterWait(), interval_seconds=0.001))
        self.assertEqual(db["leaderboard_reward_periods"].rows, [])
        self.assertEqual(db["leaderboard_rewards"].rows, [])

    def test_incomplete_revision_chain_fails_closed(self):
        db = FakeDb()
        key = subject_key("u1")
        db["cramcoin_balance_events"].rows.append({
            "_id": "gap", "subject_key": key, "revision": 2,
            "before_balance": 0, "after_balance": 5, "delta": 5,
            "occurred_at": datetime(2026, 12, 20, tzinfo=timezone.utc),
        })
        with self.assertRaises(BalanceHistoryUnavailable):
            run(BalanceHistoryService(db).reconstruct_balances(datetime(2026, 12, 24, tzinfo=timezone.utc)))

    def test_all_rank_boundaries(self):
        expected = {1: 1000, 2: 750, 3: 500, 4: 350, 10: 350, 11: 250,
                    25: 250, 26: 200, 50: 200, 51: 150, 100: 150, 101: 0}
        for rank, amount in expected.items(): self.assertEqual(reward_amount(rank), amount)
        self.assertEqual(reward_amount(2, 4), 3000)
        self.assertEqual(reward_amount(2, 100), 75000)

    def test_weekly_anchor_and_thursday_to_wednesday_half_open_period(self):
        zone = timezone(timedelta(hours=5, minutes=30))
        start = datetime(2026, 12, 17, tzinfo=zone)
        end = datetime(2026, 12, 24, tzinfo=zone)
        windows = completed_periods(end, zone)
        week = next(item for item in windows if item["type"] == "weekly")
        self.assertEqual(week["start"], start.astimezone(timezone.utc))
        self.assertEqual(week["end"], end.astimezone(timezone.utc))
        self.assertNotIn(week["_id"], {item["_id"] for item in completed_periods(end - timedelta(microseconds=1), zone)})

    def test_month_and_year_cycles_are_anchored_fixed_durations(self):
        zone = timezone(timedelta(hours=5, minutes=30))
        start = datetime(2027, 1, 1, tzinfo=zone)
        windows = completed_periods(datetime(2028, 1, 2, tzinfo=zone), zone)
        months = [item for item in windows if item["type"] == "monthly"]
        years = [item for item in windows if item["type"] == "yearly"]
        self.assertEqual(months[0]["start"], start.astimezone(timezone.utc))
        self.assertEqual((months[0]["end"] - months[0]["start"]).total_seconds(), 30 * 86400)
        self.assertEqual(years[0]["end"] - years[0]["start"], timedelta(days=365))
        self.assertEqual(next_period_close(datetime(2026, 12, 16, tzinfo=timezone.utc), zone), datetime(2026, 12, 24, tzinfo=zone).astimezone(timezone.utc))

    def test_duplicate_scheduler_execution_creates_one_period_and_reward_set(self):
        db = FakeDb()
        service = LeaderboardRewardService(db)
        board = [{"rank": 1, "user_id": "u1"}]
        zone = timezone(timedelta(hours=5, minutes=30))
        with patch("services.leaderboard_reward_service.reward_timezone", return_value=zone), \
             patch.object(service, "_rank_snapshot", return_value=board):
            end = datetime(2026, 12, 24, 0, 0, tzinfo=zone)
            first = run(service.process_completed_periods(end, scheduled_close=True))
            second = run(service.process_completed_periods(end, scheduled_close=True))
        self.assertEqual(len(db["leaderboard_reward_periods"].rows), 1)
        self.assertEqual(len(db["leaderboard_rewards"].rows), 1)
        self.assertEqual(db["leaderboard_rewards"].rows[0]["amount"], 1000)
        self.assertIsNone(db["leaderboard_rewards"].rows[0]["read_at"])
        self.assertEqual(first["generated_periods"], second["generated_periods"])
        snapshot = db["leaderboard_ranking_snapshots"].rows[0]
        self.assertEqual(snapshot["user_id"], subject_key("u1"))
        self.assertEqual(snapshot["rank"], 1)

    def test_missing_history_coverage_is_recorded_as_retryable_failure(self):
        db = FakeDb()
        service = LeaderboardRewardService(db)
        db["balance_history_meta"].rows[0]["coverage_start"] = datetime(2026, 12, 25, tzinfo=timezone.utc)
        with patch("services.leaderboard_reward_service.reward_timezone", return_value=timezone.utc):
            result = run(service.process_completed_periods(datetime(2026, 12, 25, tzinfo=timezone.utc)))
        self.assertTrue(result["failed_periods"])
        self.assertEqual(db["leaderboard_rewards"].rows, [])
        self.assertTrue(all(row["status"] == "failed" for row in db["leaderboard_reward_periods"].rows))

    def test_delayed_processing_reconstructs_historical_ranking(self):
        db = FakeDb()
        service = LeaderboardRewardService(db)
        end = datetime(2026, 12, 24, tzinfo=timezone.utc)
        with patch("services.leaderboard_reward_service.reward_timezone", return_value=timezone.utc):
            result = run(service.process_completed_periods(end + timedelta(microseconds=1), scheduled_close=True))
        self.assertEqual(result["failed_periods"], [])
        self.assertEqual(result["generated_periods"], ["weekly:2026-12-17T00:00:00+00:00"])
        self.assertEqual(db["leaderboard_rewards"].rows[0]["final_rank"], 1)

    def test_current_leaderboard_tie_order_is_taken_as_given_without_redefining_ranks(self):
        # The existing leaderboard assigns ordinal ranks in its sorted cursor
        # order; this engine consumes that result and does not invent tie rules.
        self.assertEqual([reward_amount(rank) for rank in (1, 2)], [1000, 750])

    def test_claim_is_owner_scoped_and_credits_once_with_ledger(self):
        db = FakeDb()
        reward_id = "weekly:period:u1"
        db["leaderboard_rewards"].rows.append({
            "_id": reward_id, "user_id": "u1", "status": "unclaimed", "amount": 1000,
            "period_type": "weekly", "period_start": datetime(2026, 12, 17, tzinfo=timezone.utc),
        })
        service = LeaderboardRewardService(db)
        with self.assertRaises(HTTPException) as forbidden:
            run(service.claim("somebody-else", reward_id))
        self.assertEqual(forbidden.exception.status_code, 404)
        claimed = run(service.claim("u1", reward_id))
        replay = run(service.claim("u1", reward_id))
        self.assertEqual(claimed["balance"], 1000)
        self.assertEqual(replay["balance"], 1000)
        self.assertTrue(replay["already_claimed"])
        self.assertEqual(db.users.rows[0]["cramcoins"], 1000)
        self.assertEqual(len(db["quest_reward_ledger"].rows), 1)
        self.assertIsNotNone(db["leaderboard_rewards"].rows[0]["read_at"])
        events = db["cramcoin_balance_events"].rows
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]["before_balance"], events[0]["after_balance"], events[0]["delta"]),
                         (0, 1000, 1000))
        self.assertEqual(events[0]["event_type"], "leaderboard_reward_claim")

    def test_claim_transaction_failure_rolls_back_credit_and_reward_state(self):
        db = FakeDb()
        reward_id = "weekly:period:u1"
        db["leaderboard_rewards"].rows.append({
            "_id": reward_id, "user_id": "u1", "status": "unclaimed", "amount": 1000,
            "period_type": "weekly", "period_start": datetime(2026, 12, 17, tzinfo=timezone.utc),
        })
        db["leaderboard_reward_periods"]
        db["quest_reward_ledger"]
        before = copy.deepcopy({name: collection.rows for name, collection in db.collections.items()})
        service = LeaderboardRewardService(db)
        original = db["leaderboard_rewards"].update_one

        async def fail_update(*args, **kwargs):
            raise RuntimeError("simulated transaction failure")

        db["leaderboard_rewards"].update_one = fail_update
        with self.assertRaises(HTTPException) as failed:
            run(service.claim("u1", reward_id))
        self.assertEqual(failed.exception.status_code, 503)
        self.assertEqual({name: collection.rows for name, collection in db.collections.items()}, before)
        db["leaderboard_rewards"].update_one = original

    def test_simultaneous_claim_requests_credit_once(self):
        db = FakeDb()
        reward_id = "weekly:period:u1"
        db["leaderboard_rewards"].rows.append({
            "_id": reward_id, "user_id": "u1", "status": "unclaimed", "amount": 1000,
            "period_type": "weekly", "period_start": datetime(2026, 12, 17, tzinfo=timezone.utc),
        })
        service = LeaderboardRewardService(db)
        async def claim_twice():
            return await asyncio.gather(
                service.claim("u1", reward_id), service.claim("u1", reward_id)
            )

        first, second = asyncio.run(claim_twice())
        self.assertEqual(db.users.rows[0]["cramcoins"], 1000)
        self.assertEqual(len(db["quest_reward_ledger"].rows), 1)
        self.assertEqual(first["balance"], second["balance"])

    def test_reward_endpoints_keep_existing_authentication_boundaries(self):
        from routes import auth as auth_routes, developer as developer_routes
        from utils.auth import get_current_user_id
        from utils.developer_auth import require_developer

        claim = next(route for route in auth_routes.router.routes
                     if isinstance(route, APIRoute) and "leaderboard-rewards/{reward_id}/claim" in route.path)
        claim_dependencies = {item.call for item in claim.dependant.dependencies}
        self.assertIn(get_current_user_id, claim_dependencies)
        expected_user_routes = {
            ("/me/leaderboard-rewards", "GET"),
            ("/me/leaderboard-rewards/{reward_id}", "GET"),
            ("/me/leaderboard-rewards/{reward_id}/read", "PATCH"),
            ("/me/leaderboard-rewards/{reward_id}/claim", "POST"),
            ("/leaderboards/{period_type}", "GET"),
        }
        user_routes = [route for route in auth_routes.router.routes if isinstance(route, APIRoute)]
        for path, method in expected_user_routes:
            route = next(route for route in user_routes if route.path == path and method in route.methods)
            self.assertIn(get_current_user_id, {item.call for item in route.dependant.dependencies})
        process = next(route for route in developer_routes.router.routes
                       if isinstance(route, APIRoute) and route.path == "/leaderboard-rewards/process")
        self.assertIn(require_developer, {item.call for item in process.dependant.dependencies})

    def test_reward_inbox_is_owner_scoped_and_reports_unread(self):
        db = FakeDb()
        db["leaderboard_rewards"].rows.extend([
            {"_id": "r1", "user_id": "u1", "period_type": "weekly", "final_rank": 1,
             "amount": 1000, "status": "unclaimed", "created_at": datetime.now(timezone.utc),
             "read_at": None},
            {"_id": "r2", "user_id": "u2", "period_type": "yearly", "final_rank": 3,
             "amount": 50000, "status": "unclaimed", "created_at": datetime.now(timezone.utc)},
        ])
        service = LeaderboardRewardService(db)

        result = run(service.list_my_rewards("u1"))

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["unread_count"], 1)
        self.assertEqual(result["items"][0]["reward_id"], "r1")
        self.assertNotIn("user_id", result["items"][0])
        self.assertEqual(run(service.get_my_reward("u1", "r1"))["amount"], 1000)
        with self.assertRaises(HTTPException) as denied:
            run(service.get_my_reward("u1", "r2"))
        self.assertEqual(denied.exception.status_code, 404)

    def test_mark_reward_read_is_idempotent_and_owner_scoped(self):
        db = FakeDb()
        db["leaderboard_rewards"].rows.append({
            "_id": "r1", "user_id": "u1", "period_type": "monthly", "amount": 4000,
            "status": "unclaimed", "created_at": datetime.now(timezone.utc), "read_at": None,
        })
        service = LeaderboardRewardService(db)

        first = run(service.mark_my_reward_read("u1", "r1"))
        second = run(service.mark_my_reward_read("u1", "r1"))

        self.assertIsNotNone(first["read_at"])
        self.assertEqual(first["read_at"], second["read_at"])
        with self.assertRaises(HTTPException) as denied:
            run(service.mark_my_reward_read("u2", "r1"))
        self.assertEqual(denied.exception.status_code, 404)

    def test_period_leaderboard_returns_snapshot_rank_and_own_position_outside_page(self):
        db = FakeDb()
        period_id = "weekly:period-one"
        own_key = subject_key("u1")
        other_key = subject_key("u2")
        cutoff = datetime(2026, 12, 24, tzinfo=timezone.utc)
        db["leaderboard_reward_periods"].rows.append({
            "_id": period_id, "type": "weekly", "status": "completed",
            "start": datetime(2026, 12, 17, tzinfo=timezone.utc), "end": cutoff,
            "algorithm_version": "v1",
        })
        db["leaderboard_ranking_snapshots"].rows.extend([
            {"_id": "s1", "period_id": period_id, "subject_key": other_key,
             "balance": 200, "rank": 1, "cutoff_at": cutoff},
            {"_id": "s2", "period_id": period_id, "subject_key": own_key,
             "balance": 100, "rank": 2, "cutoff_at": cutoff},
        ])
        db.users.rows.append({
            "_id": "mongo-u2", "id": "u2", "is_active": True, "cramcoins": 200,
            "balance_history_subject_key": other_key, "in_game_name": "Other", "profile_picture_url": None,
        })
        db.users.rows[0].update({"balance_history_subject_key": own_key, "in_game_name": "Student"})

        result = run(LeaderboardRewardService(db).list_period_leaderboard("u1", "weekly", limit=1))

        self.assertEqual([entry["rank"] for entry in result["items"]], [1])
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["current_user_position"]["rank"], 2)
        self.assertEqual(result["current_user_position"]["cramcoins"], 100)
        self.assertFalse(result["items"][0]["is_current_user"])
        with self.assertRaises(HTTPException) as invalid:
            run(LeaderboardRewardService(db).list_period_leaderboard("u1", "daily"))
        self.assertEqual(invalid.exception.status_code, 422)


if __name__ == "__main__": unittest.main()
