"""The endless feed: spaced-repetition reviews mixed with weighted new drills, plus variety.

The scheduler only sees ``Entry`` values (an id, a variety group, a weight, and the sides
it can be drilled from) and a schedule keyed by ``[itemId, side]``, so other kinds of feed
items can join openings without changing it.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from math import isfinite
from random import Random
from typing import Literal, NamedTuple, cast

from chugg.models import LineProgress, OpeningLine, Side
from chugg.progress import valid_id, with_schedule
from chugg.schedule import Slot

POPULARITY_EXPONENT = 0.7
# The exploration share blends popularity weights with a uniform pick:
# (1 - alpha) * w / total + alpha / n. The home screen slider spans Popular..Random.
EXPLORATION_MIN = 0.05
EXPLORATION_MAX = 1.0
# While reviews are due and new drills remain, this share of picks is a review.
REVIEW_SHARE = 0.7
SIDES: tuple[Side, ...] = ("w", "b")
# Recently played items sit out this many draws; the list is saved so a reload keeps it.
COOLDOWN = 5

type DrillKey = tuple[str, Side]


class Entry(NamedTuple):
    """What the scheduler needs to know about one feed item."""

    id: str
    # Items sharing a group (an opening family) are kept from running back to back.
    group: str
    # Popularity: new drills are picked with this weight, softened and blended by exploration.
    weight: float
    sides: tuple[Side, ...] = SIDES


class Pick(NamedTuple):
    id: str
    side: Side
    # Why it was picked: a due review, an unseen drill, or (nothing else left) the drill
    # closest to due, reviewed early.
    kind: Literal["review", "new", "early"]


def line_entry(line: OpeningLine) -> Entry:
    return Entry(line["id"], line["familyId"], line["popularity"])


def schedule_of(progress: Iterable[LineProgress]) -> dict[DrillKey, Slot]:
    """Every practiced drill's slot; records from before scheduling derive theirs."""
    return {
        (row["lineId"], row["side"]): Slot(scheduled["box"], scheduled["dueAt"])
        for row in progress
        for scheduled in (with_schedule(row),)
    }


def validate_exploration(value: object) -> float | None:
    """A saved slider value, clamped to the slider's range; anything unreadable is None."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value):
        return None
    return min(EXPLORATION_MAX, max(EXPLORATION_MIN, float(value)))


def validate_recent(value: object) -> list[str]:
    """Sanitize the saved cooldown list; unreadable entries are simply forgotten."""
    if not isinstance(value, list):
        return []
    ids: list[str] = []
    for item in cast(list[object], value):
        if valid_id(item) and item not in ids:
            ids.append(item)
    return ids[:COOLDOWN]


def push_recent(item_id: str, recent: Sequence[str]) -> list[str]:
    """Put the item just played at the front of the cooldown, keeping the newest few."""
    return [item_id, *(item for item in recent if item != item_id)][:COOLDOWN]


def unit(rng: Callable[[], float]) -> float:
    value = rng()
    if not isfinite(value) or not 0 <= value < 1:
        raise ValueError("Sampling RNG must return a number in [0, 1).")
    return value


def sample_side(rng: Callable[[], float] | None = None) -> Side:
    # A freshly seeded generator per pick: browser runtimes can start the module-level
    # random sequence from a fixed startup seed, which would replay the same draws.
    return "w" if unit(rng or Random().random) < 0.5 else "b"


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


def variety_pool(entries: Sequence[Entry], recent_ids: Sequence[str]) -> list[Entry]:
    """Drop cooled-down items, then the last item's group; each step yields if it empties."""
    recent = set(recent_ids)
    last = next((entry for entry in entries if recent_ids and entry.id == recent_ids[0]), None)
    fresh = [entry for entry in entries if entry.id not in recent]
    varied = [entry for entry in fresh if not last or entry.group != last.group]
    return varied or fresh or list(entries)


def feed_status(
    entries: Sequence[Entry], schedule: Mapping[DrillKey, Slot], now: int
) -> tuple[int, int]:
    """How many drills in the feed are due for review, and how many are new."""
    due = new = 0
    for entry in entries:
        for side in entry.sides:
            slot = schedule.get((entry.id, side))
            if slot is None:
                new += 1
            elif slot.due_at <= now:
                due += 1
    return due, new


def next_drill(
    entries: Sequence[Entry],
    schedule: Mapping[DrillKey, Slot],
    *,
    recent_ids: Sequence[str] = (),
    exploration: float = EXPLORATION_MIN,
    now: int,
    rng: Callable[[], float] | None = None,
) -> Pick | None:
    """The feed's next drill; None only when there are no entries at all.

    Due reviews come first, lowest box (most recently missed) first, mixed with new
    drills, which keep the popularity and exploration weighting. With nothing due and
    nothing new, the drill closest to due is reviewed early, so the feed never runs out.
    """
    draw = rng or Random().random
    candidates = [entry for entry in entries if entry.sides]
    if not candidates:
        return None
    pool = variety_pool(candidates, recent_ids)
    reviews: list[tuple[Slot, str, Side]] = [
        (slot, entry.id, side)
        for entry in pool
        for side in entry.sides
        if (slot := schedule.get((entry.id, side))) is not None
    ]
    due = [review for review in reviews if review[0].due_at <= now]

    def unseen_sides(entry: Entry) -> list[Side]:
        return [side for side in entry.sides if (entry.id, side) not in schedule]

    unseen = [entry for entry in pool if unseen_sides(entry)]
    if due and (not unseen or unit(draw) < REVIEW_SHARE):
        _, item_id, side = min(due, key=lambda review: (review[0].box, review[0].due_at))
        return Pick(item_id, side, "review")
    if unseen:
        entry = weighted_pick(unseen, lambda row: row.weight, draw, exploration)
        sides = unseen_sides(entry)
        return Pick(entry.id, sides[0] if len(sides) == 1 else sample_side(draw), "new")
    _, item_id, side = min(reviews, key=lambda review: (review[0].due_at, review[0].box))
    return Pick(item_id, side, "early")
