"""Inspect or activate the spendable-balance history baseline.

Run from ``backend`` with the application stopped. The default is read-only.
Activation is resumable but must only be run during an approved maintenance
window after all old writers have stopped.
"""
import argparse
import asyncio

from database.db import close_mongo_connection, connect_to_mongo, get_database
from services.balance_history_service import BalanceHistoryService


async def main(apply: bool) -> None:
    # The default preflight must not create indexes. Application startup owns
    # index initialization; activation itself only writes when --apply is set.
    await connect_to_mongo(initialize_indexes=False)
    try:
        service = BalanceHistoryService(await get_database())
        result = await service.activate_baseline(dry_run=not apply, confirm=apply)
        print({
            key: value for key, value in result.items()
            if key not in {"conflicts"}
        })
        if result.get("conflicts"):
            print(f"conflict_count={len(result['conflicts'])}")
    finally:
        await close_mongo_connection()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspect or activate Cramcoin balance history.")
    parser.add_argument(
        "--apply", action="store_true",
        help="Write/resume baselines and activate coverage. Requires the application to be stopped.",
    )
    args = parser.parse_args()
    asyncio.run(main(args.apply))
