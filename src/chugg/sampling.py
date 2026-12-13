"""Weighted feed-item sampling with exploration, cooldown, and per-side draw history."""

from collections.abc import Callable, Mapping, Sequence
from math import isfinite
from random import Random
from typing import cast

from chugg.models import FeedItem, Side, SideFilter
from chugg.progress import MAX_COUNT, integer, mapping, valid_id

POPULARITY_EXPONENT = 0.7
# The exploration share blends popularity weights with a uniform pick:
# (1 - alpha) * w / total + alpha / n. The home screen slider spans Popular..Random.
EXPLORATION_MIN = 0.05
EXPLORATION_MAX = 1.0
# Rejection sampling retires an opening from one side once it has been drawn this often.
SAMPLE_LIMIT = 2
SIDES: tuple[Side, ...] = ("w", "b")
# The cooldown keeps this many most recently started lines out of the next draw.
RECENT_LIMIT = 5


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


def validate_exploration(value: object) -> float:
    """The device's saved slider value, clamped to the slider; anything else is the default."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value):
        return EXPLORATION_MIN
    return min(EXPLORATION_MAX, max(EXPLORATION_MIN, float(value)))


def validate_recent(value: object) -> list[str]:
    """The device's saved cooldown, most recent first; unreadable entries are forgotten."""
    if not isinstance(value, list):
        return []
    recent: list[str] = []
    for item in cast(list[object], value):
        if valid_id(item) and item not in recent:
            recent.append(item)
    return recent[:RECENT_LIMIT]


def push_recent(line_id: str, recent: Sequence[str]) -> list[str]:
    """Put a just-started line at the front of the cooldown."""
    if not valid_id(line_id):
        raise ValueError("Invalid recent line.")
    return [line_id, *(item for item in recent if item != line_id)][:RECENT_LIMIT]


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


def feed_sides(side: SideFilter = "any", fixed: Side | None = None) -> tuple[Side, ...]:
    """The sides a feed draws for: both, unless the feed or the item fixes one."""
    sides = SIDES if side == "any" else (side,)
    return sides if fixed is None else tuple(option for option in sides if option == fixed)


def with_tag(items: Sequence[FeedItem], tag: str = "all") -> list[FeedItem]:
    """The items carrying one tag (an opening family ID); empty or "all" keeps every item."""
    return [item for item in items if not tag or tag == "all" or tag in item["tags"]]


def available_sides(
    item: FeedItem, sampled: Mapping[str, int] | None = None, side: SideFilter = "any"
) -> list[Side]:
    """Sides this item can still be drawn for: fewer than SAMPLE_LIMIT draws so far."""
    counts = sampled or {}
    return [
        option
        for option in feed_sides(side, item["side"])
        if counts.get(sample_key(item["id"], option), 0) < SAMPLE_LIMIT
    ]


def available_items(
    items: Sequence[FeedItem],
    sampled: Mapping[str, int] | None = None,
    side: SideFilter = "any",
) -> list[FeedItem]:
    """Items rejection sampling still accepts: at least one side left to draw."""
    return [item for item in items if available_sides(item, sampled, side)]


def remaining_draws(
    items: Sequence[FeedItem],
    sampled: Mapping[str, int] | None = None,
    *,
    family_id: str = "all",
    side: SideFilter = "any",
) -> int:
    """How many item-and-side drills the (filtered) sampler can still produce."""
    return sum(len(available_sides(item, sampled, side)) for item in with_tag(items, family_id))


def total_draws(
    items: Sequence[FeedItem], *, family_id: str = "all", side: SideFilter = "any"
) -> int:
    """How many item-and-side drills the (filtered) feed holds before any draws."""
    return sum(len(feed_sides(side, item["side"])) for item in with_tag(items, family_id))


def sample_available_side(
    item: FeedItem,
    sampled: Mapping[str, int] | None = None,
    rng: Callable[[], float] | None = None,
    side: SideFilter = "any",
) -> Side:
    """Pick a side the item can still be drawn for; random while both remain."""
    sides = available_sides(item, sampled, side)
    if len(sides) == 1:
        return sides[0]
    if not sides:
        # Nothing left to draw: callers check first, but stay within the filters anyway.
        return item["side"] or (sample_side(rng) if side == "any" else side)
    return sample_side(rng)


def sample_item(
    items: Sequence[FeedItem],
    *,
    family_id: str = "all",
    side: SideFilter = "any",
    recent_ids: Sequence[str] = (),
    sampled: Mapping[str, int] | None = None,
    exploration: float = EXPLORATION_MIN,
    rng: Callable[[], float] | None = None,
) -> FeedItem | None:
    # Rejecting up front draws from the same distribution as redrawing until an item is
    # accepted, without the unbounded retries; exhausting every item and side yields no
    # pick at all.
    remaining = available_items(with_tag(items, family_id), sampled, side)
    if not remaining:
        return None
    recent = set(recent_ids)
    # Unlike the sampling limit, the cooldown yields rather than run out of items.
    pool = [item for item in remaining if item["id"] not in recent] or remaining
    return weighted_pick(pool, lambda item: item["weight"], rng or Random().random, exploration)
