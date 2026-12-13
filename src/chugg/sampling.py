"""The endless feed: spaced-repetition reviews mixed with weighted new drills, plus variety."""

from collections.abc import Callable, Iterable, Sequence
from math import isfinite
from random import Random
from typing import Literal, NamedTuple, cast

from chugg.models import FeedItem, LineProgress, Side, SideFilter
from chugg.progress import valid_id

POPULARITY_EXPONENT = 0.7
# The exploration share blends popularity weights with a uniform pick:
# (1 - alpha) * w / total + alpha / n. The home screen slider spans Popular..Random.
EXPLORATION_MIN = 0.05
EXPLORATION_MAX = 1.0
# When reviews are due and new drills remain, this share of picks is a review.
REVIEW_SHARE = 0.7
SIDES: tuple[Side, ...] = ("w", "b")
# The cooldown keeps this many most recently started items out of the next draw.
RECENT_LIMIT = 5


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
    remaining = unit(rng)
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


type DrillKey = tuple[str, Side]


class Pick(NamedTuple):
    item: FeedItem
    side: Side
    # Why it was picked: a due review, an unseen drill, or (nothing else left) the
    # drill closest to due, reviewed early.
    kind: Literal["review", "new", "early"]


def index_progress(progress: Iterable[LineProgress]) -> dict[DrillKey, LineProgress]:
    return {(row["lineId"], row["side"]): row for row in progress}


def variety_group(item: FeedItem) -> str:
    """Items sharing a group (an opening family) are kept from running back to back."""
    return item["tags"][0] if item["tags"] else item["id"]


def variety_pool(items: Sequence[FeedItem], recent_ids: Sequence[str]) -> list[FeedItem]:
    """Drop cooled-down items, then the last item's group; each step yields if it empties."""
    recent = set(recent_ids)
    last = next((item for item in items if recent_ids and item["id"] == recent_ids[0]), None)
    fresh = [item for item in items if item["id"] not in recent]
    varied = [item for item in fresh if not last or variety_group(item) != variety_group(last)]
    return varied or fresh or list(items)


def feed_status(
    items: Sequence[FeedItem],
    progress: Iterable[LineProgress],
    *,
    family_id: str = "all",
    side: SideFilter = "any",
    now: int,
) -> tuple[int, int]:
    """How many drills in the (filtered) feed are due for review, and how many are new."""
    seen = index_progress(progress)
    due = new = 0
    for item in with_tag(items, family_id):
        for option in feed_sides(side, item["side"]):
            record = seen.get((item["id"], option))
            if record is None:
                new += 1
            elif record["dueAt"] <= now:
                due += 1
    return due, new


def unit(rng: Callable[[], float]) -> float:
    value = rng()
    if not isfinite(value) or not 0 <= value < 1:
        raise ValueError("Sampling RNG must return a number in [0, 1).")
    return value


def next_drill(
    items: Sequence[FeedItem],
    progress: Iterable[LineProgress] = (),
    *,
    family_id: str = "all",
    side: SideFilter = "any",
    recent_ids: Sequence[str] = (),
    exploration: float = EXPLORATION_MIN,
    now: int,
    rng: Callable[[], float] | None = None,
) -> Pick | None:
    """The feed's next drill; None only when the filters match no item at all.

    Due reviews come first, lowest box (most recently missed) first, mixed with new
    drills, which keep the popularity and exploration weighting. With nothing due and
    nothing new, the drill closest to due is reviewed early, so the feed never runs out.
    """
    draw = rng or Random().random
    seen = index_progress(progress)

    def unseen_sides(item: FeedItem) -> list[Side]:
        return [
            option for option in feed_sides(side, item["side"]) if (item["id"], option) not in seen
        ]

    candidates = [item for item in with_tag(items, family_id) if feed_sides(side, item["side"])]
    if not candidates:
        return None
    pool = variety_pool(candidates, recent_ids)
    reviews: list[tuple[LineProgress, FeedItem, Side]] = [
        (seen[item["id"], option], item, option)
        for item in pool
        for option in feed_sides(side, item["side"])
        if (item["id"], option) in seen
    ]
    due = [review for review in reviews if review[0]["dueAt"] <= now]
    unseen = [item for item in pool if unseen_sides(item)]
    if due and (not unseen or unit(draw) < REVIEW_SHARE):
        _, item, option = min(due, key=lambda review: (review[0]["box"], review[0]["dueAt"]))
        return Pick(item, option, "review")
    if unseen:
        item = weighted_pick(unseen, lambda row: row["weight"], draw, exploration)
        options = unseen_sides(item)
        return Pick(item, options[0] if len(options) == 1 else sample_side(draw), "new")
    _, item, option = min(reviews, key=lambda review: (review[0]["dueAt"], review[0]["box"]))
    return Pick(item, option, "early")
