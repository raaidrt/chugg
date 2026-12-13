"""Popularity-weighted sampling with exploration, cooldown, and per-side draw history."""

from collections.abc import Callable, Mapping, Sequence
from math import isfinite
from random import Random
from typing import cast

from chugg.models import FeedSettings, OpeningLine, Side, SideFilter
from chugg.progress import MAX_COUNT, integer, mapping, valid_id

POPULARITY_EXPONENT = 0.7
# The exploration share blends popularity weights with a uniform pick:
# (1 - alpha) * w / total + alpha / n. The home screen slider spans Popular..Random.
EXPLORATION_MIN = 0.05
EXPLORATION_MAX = 1.0
# Rejection sampling retires an opening from one side once it has been drawn this often.
SAMPLE_LIMIT = 2
SIDES: tuple[Side, ...] = ("w", "b")
# How many recently shown lines the cooldown avoids.
RECENT_LIMIT = 5
DEFAULT_FEED: FeedSettings = {"exploration": EXPLORATION_MIN, "recentIds": [], "side": "any"}


def feed_sides(side: SideFilter) -> tuple[Side, ...]:
    """The sides a feed filter allows the sampler to draw."""
    return SIDES if side == "any" else (side,)


def validate_feed(value: object) -> FeedSettings:
    """Sanitize stored feed state field by field; unreadable fields fall back to defaults."""
    if not mapping(value):
        return {**DEFAULT_FEED, "recentIds": []}
    exploration = value.get("exploration")
    recent = value.get("recentIds")
    side = value.get("side")
    return {
        "exploration": min(EXPLORATION_MAX, max(EXPLORATION_MIN, float(exploration)))
        if isinstance(exploration, (int, float))
        and not isinstance(exploration, bool)
        and isfinite(exploration)
        else EXPLORATION_MIN,
        "recentIds": [item for item in cast(list[object], recent) if valid_id(item)][:RECENT_LIMIT]
        if isinstance(recent, list)
        else [],
        "side": side if side in ("any", "w", "b") else "any",
    }


def remember_recent(line_id: str, recent_ids: Sequence[str]) -> list[str]:
    """Put a shown line at the front of the cooldown, without duplicates."""
    return [line_id, *(item for item in recent_ids if item != line_id)][:RECENT_LIMIT]


def sample_key(line_id: str, side: Side) -> str:
    # White and Black are separate drills, and the tally keeps them apart the way
    # progress records already do with their compound [lineId, side] key.
    return f"{line_id}:{side}"


def valid_sample_key(key: str) -> bool:
    line_id, _, side = key.rpartition(":")
    return bool(line_id) and side in SIDES and valid_id(key)


def validate_samples(value: object) -> dict[str, int]:
    """Sanitize the device's tally; unreadable entries are simply forgotten."""
    if not mapping(value):
        return {}
    return {
        key: int(count)
        for key, count in value.items()
        if valid_sample_key(key) and integer(count) and count > 0
    }


def count_sample(line_id: str, side: Side, counts: dict[str, int]) -> dict[str, int]:
    key = sample_key(line_id, side)
    if not valid_sample_key(key):
        raise ValueError("Invalid sampled line.")
    return {**counts, key: min(MAX_COUNT, counts.get(key, 0) + 1)}


def sample_side(rng: Callable[[], float] | None = None) -> Side:
    # A freshly seeded generator per pick: browser runtimes can start the module-level
    # random sequence from a fixed startup seed, which would replay the same draws.
    return "w" if (rng or Random().random)() < 0.5 else "b"


def valid_count(value: float) -> float:
    return value if isfinite(value) and value > 0 else 0


def weighted_pick[T](
    items: Sequence[T],
    get_count: Callable[[T], float],
    rng: Callable[[], float],
    exploration: float = EXPLORATION_MIN,
) -> T:
    weights = [valid_count(get_count(item)) ** POPULARITY_EXPONENT for item in items]
    total = sum(weights)
    remaining = rng()
    if not isfinite(remaining) or not 0 <= remaining < 1:
        raise ValueError("Sampling RNG must return a number in [0, 1).")
    for item, weight in zip(items, weights, strict=True):
        remaining -= (
            ((1 - exploration) * weight / total + exploration / len(items))
            if total > 0
            else 1 / len(items)
        )
        if remaining < 0:
            return item
    return items[-1]


def available_sides(
    line_id: str, sampled: Mapping[str, int] | None = None, sides: Sequence[Side] = SIDES
) -> list[Side]:
    """Allowed sides this opening can still be drawn for: fewer than SAMPLE_LIMIT draws."""
    counts = sampled or {}
    return [side for side in sides if counts.get(sample_key(line_id, side), 0) < SAMPLE_LIMIT]


def available_lines(
    lines: Sequence[OpeningLine],
    sampled: Mapping[str, int] | None = None,
    sides: Sequence[Side] = SIDES,
) -> list[OpeningLine]:
    """Lines rejection sampling still accepts: at least one allowed side left to draw."""
    return [line for line in lines if available_sides(line["id"], sampled, sides)]


def filter_family(lines: Sequence[OpeningLine], family_id: str = "all") -> list[OpeningLine]:
    """The lines a family filter keeps; "all" or empty keeps every line."""
    return [
        line
        for line in lines
        if not family_id or family_id == "all" or line["familyId"] == family_id
    ]


def remaining_draws(
    lines: Sequence[OpeningLine],
    sampled: Mapping[str, int] | None = None,
    sides: Sequence[Side] = SIDES,
) -> int:
    """How many opening-and-side drills the sampler can still produce."""
    return sum(len(available_sides(line["id"], sampled, sides)) for line in lines)


def sample_available_side(
    line_id: str,
    sampled: Mapping[str, int] | None = None,
    rng: Callable[[], float] | None = None,
    sides: Sequence[Side] = SIDES,
) -> Side:
    """Pick an allowed side the opening can still be drawn for; random while both remain."""
    left = available_sides(line_id, sampled, sides)
    return left[0] if len(left) == 1 else sample_side(rng)


def sample_opening(
    lines: Sequence[OpeningLine],
    *,
    family_id: str = "all",
    recent_ids: Sequence[str] = (),
    sampled: Mapping[str, int] | None = None,
    exploration: float = EXPLORATION_MIN,
    rng: Callable[[], float] | None = None,
    sides: Sequence[Side] = SIDES,
) -> OpeningLine | None:
    filtered = filter_family(lines, family_id)
    # Rejecting up front draws from the same distribution as redrawing until a line is
    # accepted, without the unbounded retries; exhausting every line and side yields no
    # pick at all.
    remaining = available_lines(filtered, sampled, sides)
    if not remaining:
        return None
    recent = set(recent_ids)
    # Unlike the sampling limit, the cooldown yields rather than run out of openings.
    pool = [line for line in remaining if line["id"] not in recent] or remaining
    return weighted_pick(
        pool,
        lambda line: line["popularity"],
        rng or Random().random,
        exploration,
    )
