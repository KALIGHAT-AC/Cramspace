"""Level progression independent from spendable Cramcoins."""

from utils.auth import calculate_level

LEVEL_THRESHOLDS = {
    "Novice": 0,
    "Bronze": 1_000,
    "Silver": 2_500,
    "Gold": 5_000,
    "Platinum": 10_000,
    "Diamond": 20_000,
}
LEVELS = tuple(LEVEL_THRESHOLDS)
MAX_PROGRESSION_POINTS = 9_223_372_036_854_775_807


def progression_state(user: dict) -> tuple[str, int, int]:
    """Return baseline level, current progression points, and baseline point."""
    points = user.get("level_progression_points", 0)
    if not isinstance(points, int) or isinstance(points, bool) or points < 0:
        raise ValueError("Stored progression points are invalid")

    stored_level = user.get("level")
    fallback_level = stored_level if stored_level in LEVEL_THRESHOLDS else calculate_level(
        user.get("cramcoins", 0) if isinstance(user.get("cramcoins", 0), int) else 0
    )
    baseline = user.get("level_baseline")
    if baseline not in LEVEL_THRESHOLDS:
        baseline = fallback_level

    baseline_points = user.get("level_baseline_points", points)
    if not isinstance(baseline_points, int) or isinstance(baseline_points, bool) or baseline_points < 0 or baseline_points > points:
        # Treat malformed legacy anchors as the current level at the current
        # counter; never manufacture progression or immediately re-rank them.
        baseline = fallback_level
        baseline_points = points
    return baseline, points, baseline_points


def level_after_progression(baseline: str, points_since_baseline: int) -> str:
    """Advance from the explicit baseline using existing inter-level thresholds."""
    if baseline not in LEVEL_THRESHOLDS:
        raise ValueError("Unsupported level baseline")
    remaining = max(0, points_since_baseline)
    rank = LEVELS.index(baseline)
    while rank < len(LEVELS) - 1:
        next_cost = LEVEL_THRESHOLDS[LEVELS[rank + 1]] - LEVEL_THRESHOLDS[LEVELS[rank]]
        if remaining < next_cost:
            break
        remaining -= next_cost
        rank += 1
    return LEVELS[rank]


def progression_award_state(user: dict, earned_points: int) -> dict:
    """Calculate level and anchor fields after one eligible gameplay reward."""
    if not isinstance(earned_points, int) or isinstance(earned_points, bool) or earned_points < 0:
        raise ValueError("Progression awards must be non-negative integers")
    baseline, points, baseline_points = progression_state(user)
    new_points = points + earned_points
    if new_points > MAX_PROGRESSION_POINTS:
        raise ValueError("Progression points exceed the supported range")
    return {
        "level": level_after_progression(baseline, new_points - baseline_points),
        "level_baseline": baseline,
        "level_baseline_points": baseline_points,
        "level_progression_points": new_points,
    }


def progression_compare_fields(user: dict) -> dict:
    """Fields that make an award CAS safe, including legacy missing fields."""
    conditions = {}
    for field in ("cramcoins", "level", "level_progression_points", "level_baseline", "level_baseline_points"):
        conditions[field] = user[field] if field in user else {"$exists": False}
    return conditions
