from collections import Counter
from collections.abc import Callable
from random import Random

import pytest

from chugg.catalog import items
from chugg.feed import opening_item
from chugg.models import DrillResult, FeedItem, LineProgress, Side
from chugg.progress import record_result
from chugg.sampling import (
    EXPLORATION_MAX,
    EXPLORATION_MIN,
    RECENT_LIMIT,
    REVIEW_SHARE,
    Pick,
    feed_status,
    next_drill,
    push_recent,
    sample_side,
    validate_exploration,
    validate_recent,
    variety_pool,
)
from chugg.schedule import BOX_INTERVALS, MINUTE


def line(identifier: str, family: str, count: float) -> FeedItem:
    return opening_item(
        {
            "id": identifier,
            "familyId": family,
            "family": family,
            "popularity": count,
            "name": identifier,
            "eco": "A00",
            "moves": ["e2e4"],
            "description": "",
        }
    )


def item(identifier: str) -> FeedItem:
    """Sides depend only on an item's ID and fixed side, not its content."""
    return line(identifier, "x", 1)


def seen(line_id: str, side: Side, box: int, due: int, at: int = 0) -> LineProgress:
    """A practiced drill sitting in one Leitner box, due at the given time."""
    return {
        "lineId": line_id,
        "side": side,
        "completions": 1,
        "cleanCompletions": 1,
        "lastCompletedAt": at,
        "lastMistakes": 0,
        "lastHints": 0,
        "box": box,
        "dueAt": due,
    }


def both(line_id: str, box: int, due: int) -> list[LineProgress]:
    return [seen(line_id, "w", box, due), seen(line_id, "b", box, due)]


def sample_item(lines: list[FeedItem], **options: object) -> FeedItem | None:
    """The item of the feed's next drill with no practice history."""
    pick = next_drill(lines, now=0, **options)  # pyright: ignore[reportArgumentType]
    return pick.item if pick else None


def seeded() -> Callable[[], float]:
    seed = 2025

    def rng() -> float:
        nonlocal seed
        seed = (1664525 * seed + 1013904223) & 0xFFFFFFFF
        return seed / 4294967296

    return rng


def frequencies(lines: list[FeedItem], exploration: float = 0.05) -> dict[str, float]:
    rng = seeded()
    counts: Counter[str] = Counter()
    for _ in range(40000):
        result = next_drill(lines, exploration=exploration, now=0, rng=rng)
        assert result
        counts[result.item["id"]] += 1
    return {key: value / 40000 for key, value in counts.items()}


def test_equal_sides() -> None:
    rng = seeded()
    assert 0.48 < sum(sample_side(rng) == "w" for _ in range(10000)) / 10000 < 0.52


def test_softened_frequency_and_exploration() -> None:
    observed = frequencies(
        [line("common", "a", 1000), line("rare", "a", 10), line("unseen", "a", 0)]
    )
    total = 1000**0.7 + 10**0.7
    assert observed["common"] == pytest.approx(0.95 * 1000**0.7 / total + 0.05 / 3, abs=0.005)
    assert observed["rare"] == pytest.approx(0.95 * 10**0.7 / total + 0.05 / 3, abs=0.005)
    assert observed["unseen"] > 0.01


def test_full_exploration_is_uniform() -> None:
    observed = frequencies(
        [line("common", "a", 1000), line("rare", "a", 10), line("unseen", "a", 0)],
        exploration=1.0,
    )
    assert observed["common"] == pytest.approx(1 / 3, abs=0.01)
    assert observed["rare"] == pytest.approx(1 / 3, abs=0.01)
    assert observed["unseen"] == pytest.approx(1 / 3, abs=0.01)


def test_max_exploration_is_uniform_per_opening() -> None:
    # Family size must not matter: at maximum exploration every opening — not every
    # family — is equally likely.
    lines = [
        line("a-one", "a", 100),
        line("b-one", "b", 100),
        *[line(f"b-{i}", "b", 0) for i in range(12)],
    ]
    observed = frequencies(lines, exploration=1.0)
    for row in lines:
        assert observed[row["id"]] == pytest.approx(1 / len(lines), abs=0.005)


def test_popularity_weights_apply_per_opening() -> None:
    lines = [
        line("a-one", "a", 100),
        line("b-one", "b", 100),
        *[line(f"b-{i}", "b", 0) for i in range(12)],
    ]
    observed = frequencies(lines)
    share = 0.95 * 100**0.7 / (2 * 100**0.7) + 0.05 / 14
    assert observed["a-one"] == pytest.approx(share, abs=0.005)
    assert observed["b-one"] == pytest.approx(share, abs=0.005)


def test_filters_cooldown_and_empty_pools() -> None:
    lines = [line("a", "x", 5), line("b", "x", 0), line("c", "y", 9999)]
    assert sample_item(lines, family_id="x", recent_ids=["a"], rng=lambda: 0) == lines[1]
    assert sample_item(lines, family_id="unknown") is None
    assert sample_item([]) is None
    # The cooldown yields rather than empty the feed.
    assert sample_item(lines, family_id="x", recent_ids=["a", "b"], rng=lambda: 0) == lines[0]
    # Cooldown removes the recent line's own weight from the pick.
    candidates = [line("a-old", "a", 100), line("a-new", "a", 0), line("b", "b", 100)]
    assert sample_item(candidates, recent_ids=["a-old"], rng=lambda: 0.4) == candidates[2]


def test_variety_avoids_the_last_family_until_it_is_all_that_is_left() -> None:
    lines = [line("a1", "a", 1000), line("a2", "a", 1000), line("b1", "b", 1)]
    # "a2" is far more popular, but "a1" just ran, so the other family comes next.
    assert variety_pool(lines, ["a1"]) == [lines[2]]
    for draw in (0.0, 0.5, 0.999):
        assert sample_item(lines, recent_ids=["a1"], rng=lambda: draw) == lines[2]
    # Only the most recent item's family is held back, and only while others remain.
    assert variety_pool(lines, ["b1", "a1"]) == [lines[1]]
    assert variety_pool(lines, ["a1", "b1"]) == [lines[1]]
    assert variety_pool(lines, ["a1", "a2", "b1"]) == lines
    assert variety_pool(lines[:2], ["a1"]) == [lines[1]]
    # A cooldown id the catalog doesn't know holds nothing back.
    assert variety_pool(lines, ["gone"]) == lines


def test_side_filter_and_fixed_sides() -> None:
    lines = [line("a", "x", 100)]
    for draw in (0.0, 0.999):
        pick = next_drill(lines, side="b", now=0, rng=lambda: draw)
        assert pick and pick.side == "b"
    fixed: FeedItem = {**line("p", "x", 1), "kind": "puzzle", "side": "w"}
    assert next_drill([fixed], side="b", now=0) is None
    pick = next_drill([fixed], now=0, rng=lambda: 0.9)
    assert pick and pick.side == "w"


def test_a_new_items_unseen_side_comes_first() -> None:
    lines = [line("a", "x", 100)]
    # White is practiced and not due; the drill still left to learn is Black.
    pick = next_drill(lines, [seen("a", "w", 3, 10**12)], now=0, rng=lambda: 0)
    assert pick == Pick(lines[0], "b", "new")
    # Both sides unseen: the side is random.
    assert {
        pick.side
        for draw in (0.1, 0.9)
        if (pick := next_drill(lines, now=0, rng=iter([0.0, draw]).__next__))
    } == {"w", "b"}


def test_the_feed_never_runs_out() -> None:
    lines = [line("a", "x", 5), line("b", "y", 5)]
    # Everything practiced, nothing due: the drill closest to due is reviewed early.
    progress = [*both("a", 4, 5000), seen("b", "w", 2, 3000), seen("b", "b", 5, 9000)]
    assert next_drill(lines, progress, now=0) == Pick(lines[1], "w", "early")
    # Only feed filters that match nothing leave the feed empty.
    assert next_drill(lines, progress, family_id="z", now=0) is None
    # A long session never sees an exhausted state.
    rng = Random(4).random
    recent: list[str] = []
    history: list[LineProgress] = []
    for step in range(500):
        pick = next_drill(items, history, recent_ids=recent, now=step * 30_000, rng=rng)
        assert pick
        recent = push_recent(pick.item["id"], recent)
        history = complete(history, pick, step * 30_000 + 20_000, mistakes=step % 3 == 0)


def test_due_reviews_come_first_most_recently_missed_first() -> None:
    lines = [line("a", "x", 1), line("b", "y", 1), line("c", "z", 1)]
    progress = [
        *both("a", 3, 100),
        *both("b", 0, 500),
        seen("c", "w", 0, 200),
        seen("c", "b", 6, 10**12),
    ]
    # Nothing new is left, so every pick is a due review: box 0 first, then the oldest due.
    assert next_drill(lines, progress, now=1000) == Pick(lines[2], "w", "review")
    assert next_drill(lines, progress, recent_ids=["c"], now=1000) == Pick(lines[1], "w", "review")
    assert next_drill(lines, progress, recent_ids=["c", "b"], now=1000) == Pick(
        lines[0], "w", "review"
    )
    # Not yet due is not a review.
    assert next_drill(lines, progress, recent_ids=["c", "b"], now=50) == Pick(
        lines[0], "w", "early"
    )


def test_reviews_and_new_drills_are_mixed() -> None:
    lines = [line("old", "x", 1), line("new", "y", 1)]
    progress = both("old", 0, 0)
    assert next_drill(lines, progress, now=10, rng=lambda: REVIEW_SHARE - 0.01) == Pick(
        lines[0], "w", "review"
    )
    pick = next_drill(lines, progress, now=10, rng=lambda: REVIEW_SHARE)
    assert pick and pick.kind == "new" and pick.item == lines[1]
    rng = seeded()
    kinds = Counter(
        pick.kind for _ in range(10000) if (pick := next_drill(lines, progress, now=10, rng=rng))
    )
    assert kinds["review"] / 10000 == pytest.approx(REVIEW_SHARE, abs=0.02)


def complete(
    history: list[LineProgress], pick: Pick, at: int, *, mistakes: bool = False, hints: int = 0
) -> list[LineProgress]:
    """Record a finished drill the way the repository does."""
    key = pick.item["id"], pick.side
    previous = next((row for row in history if (row["lineId"], row["side"]) == key), None)
    result: DrillResult = {
        "lineId": pick.item["id"],
        "side": pick.side,
        "mistakes": int(mistakes),
        "hints": hints,
        "completedAt": at,
    }
    return [row for row in history if (row["lineId"], row["side"]) != key] + [
        record_result(result, previous)
    ]


def simulate(
    lines: list[FeedItem], struggles: set[str], drills: int, *, hints: bool = False
) -> list[str]:
    """A seeded session, one drill every 30 seconds; ``struggles`` are always missed."""
    rng = Random(11).random
    recent: list[str] = []
    history: list[LineProgress] = []
    shown: list[str] = []
    for step in range(drills):
        now = step * 30_000
        pick = next_drill(lines, history, side="w", recent_ids=recent, now=now, rng=rng)
        assert pick
        shown.append(pick.item["id"])
        recent = push_recent(pick.item["id"], recent)
        missed = pick.item["id"] in struggles
        history = complete(
            history,
            pick,
            now + 20_000,
            mistakes=missed and not hints,
            hints=int(missed and hints),
        )
    return shown


def gaps(shown: list[str], item_id: str) -> list[int]:
    positions = [index for index, value in enumerate(shown) if value == item_id]
    return [later - earlier for earlier, later in zip(positions, positions[1:])]


@pytest.mark.parametrize("hints", [False, True], ids=["mistakes", "hints"])
def test_missed_drills_come_back_sooner_than_clean_recalls(hints: bool) -> None:
    lines = [line(f"l{index}", f"f{index % 4}", 10) for index in range(30)]
    shown = simulate(lines, {"l0"}, 300, hints=hints)
    counts = Counter(shown)
    # Missed every time, "l0" returns every few drills: only the cooldown spaces it out.
    assert max(gaps(shown, "l0")) <= 10
    clean = [f"l{index}" for index in range(1, 30)]
    assert counts["l0"] > 3 * max(counts[item_id] for item_id in clean)
    # Every line recalled cleanly waits longer than the missed line ever does.
    assert min(gap for item_id in clean for gap in gaps(shown, item_id)) > max(gaps(shown, "l0"))


def test_a_clean_recall_waits_longer_than_a_miss() -> None:
    lines = [line("missed", "x", 1), line("clean", "y", 1), line("other", "z", 1)]
    start = 1_000_000
    history: list[LineProgress] = []
    history = complete(history, Pick(lines[0], "w", "new"), start, mistakes=True)
    history = complete(history, Pick(lines[1], "w", "new"), start)
    history = complete(history, Pick(lines[2], "w", "new"), start)
    by_id = {row["lineId"]: row for row in history}
    assert by_id["missed"]["dueAt"] == start
    assert by_id["clean"]["dueAt"] == start + BOX_INTERVALS[1]
    # A minute later only the missed drill is due, so it is the one reviewed.
    for draw in (0.0, 0.5, 0.999):
        assert next_drill(lines, history, side="w", now=start + MINUTE, rng=lambda: draw) == Pick(
            lines[0], "w", "review"
        )
    assert feed_status(lines, history, side="w", now=start + MINUTE) == (1, 0)
    assert feed_status(lines, history, side="w", now=start + BOX_INTERVALS[1]) == (3, 0)


def test_feed_status_counts_due_and_new_drills_for_the_filters() -> None:
    lines = [line("a", "x", 5), line("b", "x", 5), line("c", "y", 5)]
    progress = [seen("a", "w", 0, 0), seen("a", "b", 3, 500), seen("c", "b", 1, 100)]
    assert feed_status(lines, [], now=0) == (0, 6)
    assert feed_status(lines, progress, now=100) == (2, 3)
    assert feed_status(lines, progress, now=1000) == (3, 3)
    assert feed_status(lines, progress, family_id="x", now=100) == (1, 2)
    assert feed_status(lines, progress, family_id="x", side="b", now=100) == (0, 1)
    assert feed_status(lines, progress, family_id="unknown", now=100) == (0, 0)


def test_saved_exploration_is_clamped_or_reset() -> None:
    assert validate_exploration(0.5) == 0.5
    assert validate_exploration(1) == EXPLORATION_MAX
    assert validate_exploration(7) == EXPLORATION_MAX
    assert validate_exploration(0) == EXPLORATION_MIN
    for invalid in (None, "0.5", True, float("nan"), float("inf"), [0.5]):
        assert validate_exploration(invalid) == EXPLORATION_MIN


def test_cooldown_is_saved_newest_first_and_bounded() -> None:
    recent: list[str] = []
    for line_id in ["a", "b", "c", "a", "d", "e", "f"]:
        recent = push_recent(line_id, recent)
    assert recent == ["f", "e", "d", "a", "c"]
    assert len(recent) == RECENT_LIMIT
    with pytest.raises(ValueError):
        push_recent("", recent)
    assert validate_recent(["a", "a", "", 3, "b", "c", "d", "e", "f"]) == ["a", "b", "c", "d", "e"]
    assert validate_recent(None) == []
    assert validate_recent({"a": 1}) == []


def test_uniform_fallback_and_invalid_counts() -> None:
    observed = frequencies([line("a", "x", float("nan")), line("b", "x", -2)])
    assert observed["a"] == pytest.approx(0.5, abs=0.005)


@pytest.mark.parametrize("draw", [1, -0.1, float("nan"), float("inf")])
def test_invalid_rng(draw: float) -> None:
    with pytest.raises(ValueError):
        sample_item([line("a", "x", 1)], rng=lambda: draw)


def test_each_pick_seeds_a_fresh_generator(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[object] = []

    class FakeRandom:
        def __init__(self) -> None:
            created.append(self)

        def random(self) -> float:
            return 0.5

    monkeypatch.setattr("chugg.sampling.Random", FakeRandom)
    next_drill([line("a", "x", 1)], now=0)
    sample_side()
    assert len(created) == 2


def catalog_sequence(seed: int, exploration: float, draws: int) -> list[str]:
    # Mirror the app's first session: one seeded generator, five-item cooldown, all new.
    rng = Random(seed).random
    recent: list[str] = []
    names: list[str] = []
    for _ in range(draws):
        pick = next_drill(items, recent_ids=recent, exploration=exploration, now=0, rng=rng)
        assert pick
        names.append(pick.item["title"])
        recent = push_recent(pick.item["id"], recent)
    return names


def test_seeded_catalog_draws() -> None:
    for seed, exploration in ((42, EXPLORATION_MIN), (2025, EXPLORATION_MAX), (7, 0.5)):
        names = catalog_sequence(seed, exploration, 25)
        assert names == GOLDEN[seed]
        # No family runs back to back.
        family = {row["title"]: row["meta"]["familyId"] for row in items}
        assert all(family[a] != family[b] for a, b in zip(names, names[1:]))


GOLDEN: dict[int, list[str]] = {
    42: [
        "Caro-Kann Defense: Advance Variation",
        "Sicilian Defense: Najdorf Variation",
        "Slav Defense: Czech Variation",
        "Nimzo-Indian Defense: Rubinstein System",
        "Sicilian Defense: Nyezhmetdinov-Rossolimo Attack",
        "Ruy Lopez: Morphy Defense",
        "Italian Game: Giuoco Piano",
        "Caro-Kann Defense: Exchange Variation",
        "Sicilian Defense: Najdorf Variation",
        "Nimzo-Indian Defense: Classical Variation",
        "Queen's Gambit Declined: Tarrasch Defense",
        "Sicilian Defense: Closed",
        "Scotch Game: Schmidt Variation",
        "Italian Game: Two Knights Defense",
        "Slav Defense: Three Knights Variation",
        "Queen's Gambit Declined: Exchange Variation",
        "French Defense: Exchange Variation",
        "Sicilian Defense: Alapin Variation",
        "Nimzo-Indian Defense: Rubinstein System",
        "Slav Defense: Exchange Variation",
        "Caro-Kann Defense: Advance Variation",
        "Ruy Lopez: Morphy Defense",
        "Italian Game: Two Knights Defense",
        "Sicilian Defense: Najdorf Variation",
        "Queen's Gambit Declined: Tarrasch Defense",
    ],
    2025: [
        "Queen's Gambit Declined: Exchange Variation",
        "Caro-Kann Defense: Classical Variation",
        "Italian Game: Giuoco Piano",
        "Queen's Gambit Accepted: Classical Defense",
        "French Defense: Winawer Variation",
        "Nimzo-Indian Defense: Rubinstein System",
        "Ruy Lopez: Berlin Defense",
        "Italian Game: Giuoco Piano, Greco's Attack",
        "Nimzo-Indian Defense: Classical Variation",
        "Sicilian Defense: Dragon Variation",
        "London System",
        "Queen's Gambit Accepted: Classical Defense",
        "French Defense: Exchange Variation",
        "Queen's Gambit Declined: Tarrasch Defense",
        "Ruy Lopez: Marshall Attack",
        "Italian Game: Giuoco Pianissimo",
        "Queen's Gambit Declined: Orthodox Defense",
        "London System",
        "Sicilian Defense: Accelerated Dragon",
        "Slav Defense: Exchange Variation",
        "French Defense: Advance Variation",
        "Nimzo-Indian Defense: Rubinstein System",
        "Queen's Gambit Accepted: Classical Defense",
        "Scandinavian Defense: Main Line",
        "Queen's Gambit Declined: Orthodox Defense",
    ],
    7: [
        "Sicilian Defense: Closed",
        "Queen's Gambit Accepted: Classical Defense",
        "Caro-Kann Defense: Advance Variation",
        "Italian Game: Giuoco Piano, Greco's Attack",
        "Ruy Lopez: Exchange Variation",
        "Italian Game: Two Knights Defense",
        "French Defense: Winawer Variation",
        "Ruy Lopez: Morphy Defense",
        "Queen's Gambit Declined: Orthodox Defense",
        "Caro-Kann Defense: Exchange Variation",
        "Scotch Game: Göring Gambit",
        "Nimzo-Indian Defense: Classical Variation",
        "Ruy Lopez: Exchange Variation",
        "Sicilian Defense: Nyezhmetdinov-Rossolimo Attack",
        "Ruy Lopez: Morphy Defense",
        "Queen's Gambit Declined: Exchange Variation",
        "Caro-Kann Defense: Advance Variation",
        "Italian Game: Giuoco Piano, Greco's Attack",
        "Slav Defense: Czech Variation",
        "Sicilian Defense: Closed",
        "Caro-Kann Defense: Panov Attack",
        "Nimzo-Indian Defense: Classical Variation",
        "Sicilian Defense: Najdorf Variation",
        "Caro-Kann Defense: Exchange Variation",
        "Slav Defense: Czech Variation",
    ],
}
