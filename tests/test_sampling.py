from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from random import Random

import pytest

from chugg.catalog import openings
from chugg.models import LineProgress, Side
from chugg.progress import record_result
from chugg.sampling import (
    COOLDOWN,
    EXPLORATION_MAX,
    EXPLORATION_MIN,
    REVIEW_SHARE,
    SIDES,
    DrillKey,
    Entry,
    Pick,
    feed_status,
    line_entry,
    next_drill,
    push_recent,
    sample_side,
    schedule_of,
    validate_exploration,
    validate_recent,
    variety_pool,
)
from chugg.schedule import BOX_INTERVALS, DAY, HOUR, MAX_BOX, MINUTE, Slot, due_at, next_box

NOW = 1_700_000_000_000
CATALOG = [line_entry(row) for row in openings]
NAMES = {row["id"]: row["name"] for row in openings}


def seeded() -> Callable[[], float]:
    seed = 2025

    def rng() -> float:
        nonlocal seed
        seed = (1664525 * seed + 1013904223) & 0xFFFFFFFF
        return seed / 4294967296

    return rng


def pick(
    entries: Sequence[Entry],
    schedule: dict[DrillKey, Slot] | None = None,
    *,
    recent: Sequence[str] = (),
    exploration: float = EXPLORATION_MIN,
    now: int = NOW,
    rng: Callable[[], float] | None = None,
) -> Pick:
    result = next_drill(
        entries, schedule or {}, recent_ids=recent, exploration=exploration, now=now, rng=rng
    )
    assert result
    return result


def frequencies(entries: list[Entry], exploration: float = 0.05) -> dict[str, float]:
    rng = seeded()
    counts: Counter[str] = Counter()
    for _ in range(40000):
        counts[pick(entries, exploration=exploration, rng=rng).id] += 1
    return {key: value / 40000 for key, value in counts.items()}


def slot(box: int, due: int = NOW) -> Slot:
    return Slot(box, due)


def test_equal_sides() -> None:
    rng = seeded()
    assert 0.48 < sum(sample_side(rng) == "w" for _ in range(10000)) / 10000 < 0.52


def test_new_drills_keep_softened_popularity_and_exploration() -> None:
    observed = frequencies(
        [Entry("common", "a", 1000), Entry("rare", "a", 10), Entry("unseen", "a", 0)]
    )
    total = 1000**0.7 + 10**0.7
    assert observed["common"] == pytest.approx(0.95 * 1000**0.7 / total + 0.05 / 3, abs=0.005)
    assert observed["rare"] == pytest.approx(0.95 * 10**0.7 / total + 0.05 / 3, abs=0.005)
    assert observed["unseen"] > 0.01


def test_full_exploration_is_uniform_per_item_not_per_group() -> None:
    entries = [Entry("a-one", "a", 100), Entry("b-one", "b", 100)] + [
        Entry(f"b-{i}", "b", 0) for i in range(12)
    ]
    observed = frequencies(entries, exploration=1.0)
    for entry in entries:
        assert observed[entry.id] == pytest.approx(1 / len(entries), abs=0.005)
    weighted = frequencies(entries)
    share = 0.95 * 100**0.7 / (2 * 100**0.7) + 0.05 / 14
    assert weighted["a-one"] == pytest.approx(share, abs=0.005)
    assert weighted["b-one"] == pytest.approx(share, abs=0.005)


def test_uniform_fallback_and_invalid_counts() -> None:
    observed = frequencies([Entry("a", "x", float("nan")), Entry("b", "x", -2)])
    assert observed["a"] == pytest.approx(0.5, abs=0.005)


@pytest.mark.parametrize("draw", [1, -0.1, float("nan"), float("inf")])
def test_invalid_rng(draw: float) -> None:
    with pytest.raises(ValueError):
        pick([Entry("a", "x", 1)], rng=lambda: draw)


def test_each_pick_seeds_a_fresh_generator(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[object] = []

    class FakeRandom:
        def __init__(self) -> None:
            created.append(self)

        def random(self) -> float:
            return 0.5

    monkeypatch.setattr("chugg.sampling.Random", FakeRandom)
    next_drill([Entry("a", "x", 1)], {}, now=NOW)
    sample_side()
    assert len(created) == 2


def test_only_an_empty_feed_has_no_next_drill() -> None:
    assert next_drill([], {}, now=NOW) is None
    assert next_drill([Entry("a", "x", 1, sides=())], {}, now=NOW) is None


def test_boxes_promote_clean_runs_and_drop_misses_to_zero() -> None:
    assert next_box(0, 0, 0) == 1
    assert next_box(3, 0, 0) == 4
    assert next_box(MAX_BOX, 0, 0) == MAX_BOX
    assert next_box(5, 1, 0) == next_box(5, 0, 1) == 0
    assert due_at(0, NOW) == NOW
    assert due_at(1, NOW) == NOW + 10 * MINUTE
    assert due_at(2, NOW) == NOW + HOUR
    assert due_at(3, NOW) == NOW + DAY
    assert due_at(99, NOW) == NOW + BOX_INTERVALS[-1]
    assert list(BOX_INTERVALS) == sorted(BOX_INTERVALS)


def progress(line_id: str, side: Side, *runs: tuple[int, int, int]) -> LineProgress:
    """A record built from (mistakes, hints, completedAt) runs, oldest first."""
    record: LineProgress | None = None
    for mistakes, hints, at in runs:
        record = record_result(
            {
                "lineId": line_id,
                "side": side,
                "mistakes": mistakes,
                "hints": hints,
                "completedAt": at,
            },
            record,
        )
    assert record
    return record


def test_a_missed_drill_is_due_before_clean_ones() -> None:
    entries = [Entry("missed", "x", 1), Entry("hinted", "y", 1), Entry("clean", "z", 1000)]
    records = [
        progress("missed", "w", (2, 0, NOW)),
        progress("hinted", "b", (0, 1, NOW)),
        progress("clean", "w", (0, 0, NOW)),
    ]
    schedule = schedule_of(records)
    later = NOW + MINUTE
    assert schedule[("missed", "w")] == Slot(0, NOW)
    assert schedule[("clean", "w")] == Slot(1, NOW + 10 * MINUTE)
    # A minute later only the missed and hinted drills are due; the clean one is not.
    assert feed_status(entries, schedule, later) == (2, 3)
    # With no new side left on any entry, a due review is always the pick.
    single = [entry._replace(sides=(side,)) for entry, side in zip(entries, "wbw", strict=True)]
    assert pick(single, schedule, now=later, rng=lambda: 0.99) == Pick("missed", "w", "review")
    assert pick(single, schedule, recent=["missed"], now=later).id == "hinted"


def test_reviews_come_lowest_box_first_then_oldest_due() -> None:
    entries = [Entry(name, name, 1, sides=("w",)) for name in ("a", "b", "c", "d")]
    schedule: dict[DrillKey, Slot] = {
        ("a", "w"): slot(2, NOW - DAY),
        ("b", "w"): slot(0, NOW - MINUTE),
        ("c", "w"): slot(0, NOW - HOUR),
        ("d", "w"): slot(1, NOW + DAY),
    }
    order: list[str] = []
    recent: list[str] = []
    for _ in range(3):
        chosen = pick(entries, schedule, recent=recent)
        assert chosen.kind == "review"
        order.append(chosen.id)
        recent = push_recent(chosen.id, recent)
    assert order == ["c", "b", "a"]


def test_due_reviews_and_new_drills_mix_about_seventy_thirty() -> None:
    entries = [Entry(f"seen-{i}", f"s{i}", 10, sides=("w",)) for i in range(10)] + [
        Entry(f"new-{i}", f"n{i}", 10, sides=("w",)) for i in range(10)
    ]
    schedule: dict[DrillKey, Slot] = {(f"seen-{i}", "w"): slot(0, NOW - MINUTE) for i in range(10)}
    rng = seeded()
    kinds = Counter(pick(entries, schedule, rng=rng).kind for _ in range(20000))
    assert kinds["review"] / 20000 == pytest.approx(REVIEW_SHARE, abs=0.01)
    assert kinds["new"] / 20000 == pytest.approx(1 - REVIEW_SHARE, abs=0.01)


def test_with_everything_seen_and_nothing_due_the_closest_to_due_comes_early() -> None:
    entries = [Entry("a", "x", 1), Entry("b", "y", 1)]
    schedule: dict[DrillKey, Slot] = {
        ("a", "w"): slot(3, NOW + DAY),
        ("a", "b"): slot(2, NOW + HOUR),
        ("b", "w"): slot(5, NOW + 7 * DAY),
        ("b", "b"): slot(4, NOW + 2 * HOUR),
    }
    assert feed_status(entries, schedule, NOW) == (0, 0)
    assert pick(entries, schedule) == Pick("a", "b", "early")
    # The cooldown still applies to early reviews.
    assert pick(entries, schedule, recent=["a"]) == Pick("b", "b", "early")


def test_an_unseen_side_is_new_even_when_the_other_side_was_practiced() -> None:
    entries = [Entry("a", "x", 1)]
    schedule: dict[DrillKey, Slot] = {("a", "w"): slot(4, NOW + DAY)}
    assert feed_status(entries, schedule, NOW) == (0, 1)
    assert {pick(entries, schedule, rng=seeded()).side for _ in range(20)} == {"b"}


def test_cooldown_and_family_variety_relax_rather_than_starve() -> None:
    entries = [Entry("a1", "a", 1000), Entry("a2", "a", 1000), Entry("b1", "b", 1)]
    # The last line's family sits out, so the rare other family is the only choice.
    assert [entry.id for entry in variety_pool(entries, ["a1"])] == ["b1"]
    for draw in (0.0, 0.5, 0.999):
        assert pick(entries, recent=["a1"], rng=lambda: draw).id == "b1"
    # With the other family on cooldown too, the same family is allowed again.
    assert [entry.id for entry in variety_pool(entries, ["b1", "a1"])] == ["a2"]
    # Everything on cooldown: nothing is left out.
    assert variety_pool(entries, ["a1", "a2", "b1"]) == entries
    # A cooldown id from another catalog changes nothing.
    assert variety_pool(entries, ["gone"]) == entries


def test_restored_cooldown_steers_the_next_draw() -> None:
    entries = [Entry("a", "x", 1000), Entry("b", "y", 1)]
    restored = validate_recent(push_recent("a", []))
    assert pick(entries, recent=restored, rng=lambda: 0.0).id == "b"


def simulate(draws: int, missed: str, seed: int = 7) -> tuple[list[Pick], dict[str, list[int]]]:
    """Play the full catalog one drill a minute: one line is always missed, the rest clean."""
    rng = Random(seed).random
    records: dict[DrillKey, LineProgress] = {}
    recent: list[str] = []
    picks: list[Pick] = []
    seen: dict[str, list[int]] = defaultdict(list)
    for index in range(draws):
        now = NOW + index * MINUTE
        chosen = next_drill(
            CATALOG, schedule_of(records.values()), recent_ids=recent, now=now, rng=rng
        )
        assert chosen, "the feed ran out"
        picks.append(chosen)
        seen[chosen.id].append(index)
        key = chosen.id, chosen.side
        wrong = int(chosen.id == missed)
        records[key] = record_result(
            {
                "lineId": chosen.id,
                "side": chosen.side,
                "mistakes": wrong,
                "hints": 0,
                "completedAt": now + 30_000,
            },
            records.get(key),
        )
        recent = push_recent(chosen.id, recent)
    return picks, seen


def test_missed_lines_come_back_sooner_and_more_often_than_clean_ones() -> None:
    missed = "london-system"
    picks, seen = simulate(300, missed)
    appearances = seen[missed]
    assert appearances, "the missed line never came up"
    gaps = [b - a for a, b in zip(appearances, appearances[1:])]
    assert len(appearances) >= 20 and max(gaps) <= 10
    clean = {line: times for line, times in seen.items() if line != missed}
    assert max(len(times) for times in clean.values()) * 3 < len(appearances)
    clean_gaps = [b - a for times in clean.values() for a, b in zip(times, times[1:])]
    assert min(clean_gaps) > max(gaps) / 2
    assert sum(clean_gaps) / len(clean_gaps) > 3 * sum(gaps) / len(gaps)
    # Every drill keeps coming: new ones first get their turn too.
    assert len({(pick.id, pick.side) for pick in picks}) == 90


def test_the_feed_never_runs_dry_and_never_repeats_a_family_back_to_back() -> None:
    picks, _ = simulate(600, "", seed=11)
    families = {row["id"]: row["familyId"] for row in openings}
    assert all(families[a.id] != families[b.id] for a, b in zip(picks, picks[1:]))
    kinds = Counter(pick.kind for pick in picks)
    assert kinds["new"] == 90 and kinds["review"] > 0 and kinds["early"] > 0


def test_feed_status_counts_due_and_new_drills() -> None:
    entries = [Entry("a", "x", 1), Entry("b", "x", 1)]
    assert feed_status(entries, {}, NOW) == (0, 4)
    schedule: dict[DrillKey, Slot] = {
        ("a", "w"): slot(0, NOW),
        ("a", "b"): slot(2, NOW + 1),
        ("gone", "w"): slot(0),
    }
    assert feed_status(entries, schedule, NOW) == (1, 2)


def catalog_sequence(seed: int, exploration: float, draws: int) -> list[str]:
    # Mirror a first session: nothing practiced yet, one generator, five-item cooldown.
    rng = Random(seed).random
    recent: list[str] = []
    names: list[str] = []
    for _ in range(draws):
        chosen = pick(CATALOG, recent=recent, exploration=exploration, rng=rng)
        assert chosen.kind == "new"
        names.append(f"{NAMES[chosen.id]} ({chosen.side})")
        recent = push_recent(chosen.id, recent)
    return names


GOLDENS = {
    (42, EXPLORATION_MIN): [
        "Caro-Kann Defense: Advance Variation (w)",
        "Sicilian Defense: Najdorf Variation (w)",
        "Slav Defense: Czech Variation (b)",
        "Nimzo-Indian Defense: Rubinstein System (w)",
        "Sicilian Defense: Nyezhmetdinov-Rossolimo Attack (w)",
        "Ruy Lopez: Morphy Defense (b)",
        "Italian Game: Giuoco Piano (w)",
        "Caro-Kann Defense: Exchange Variation (b)",
        "Sicilian Defense: Najdorf Variation (b)",
        "Nimzo-Indian Defense: Classical Variation (w)",
        "Queen's Gambit Declined: Tarrasch Defense (b)",
        "Sicilian Defense: Closed (w)",
    ],
    (2025, EXPLORATION_MAX): [
        "Queen's Gambit Declined: Exchange Variation (b)",
        "Caro-Kann Defense: Classical Variation (w)",
        "Italian Game: Giuoco Piano (b)",
        "Queen's Gambit Accepted: Classical Defense (w)",
        "French Defense: Winawer Variation (w)",
        "Nimzo-Indian Defense: Rubinstein System (b)",
        "Ruy Lopez: Berlin Defense (w)",
        "Italian Game: Giuoco Piano, Greco's Attack (b)",
        "Nimzo-Indian Defense: Classical Variation (w)",
        "Sicilian Defense: Dragon Variation (b)",
        "London System (b)",
        "Queen's Gambit Accepted: Classical Defense (b)",
    ],
    (7, 0.5): [
        "Sicilian Defense: Closed (w)",
        "Queen's Gambit Accepted: Classical Defense (w)",
        "Caro-Kann Defense: Advance Variation (w)",
        "Italian Game: Giuoco Piano, Greco's Attack (b)",
        "Ruy Lopez: Exchange Variation (w)",
        "Italian Game: Two Knights Defense (w)",
        "French Defense: Winawer Variation (b)",
        "Ruy Lopez: Morphy Defense (w)",
        "Queen's Gambit Declined: Orthodox Defense (b)",
        "Caro-Kann Defense: Exchange Variation (w)",
        "Scotch Game: Göring Gambit (w)",
        "Nimzo-Indian Defense: Classical Variation (w)",
    ],
}


@pytest.mark.parametrize("seed, exploration", list(GOLDENS))
def test_seeded_catalog_draws(seed: int, exploration: float) -> None:
    assert catalog_sequence(seed, exploration, 12) == GOLDENS[seed, exploration]


def test_saved_exploration_is_clamped_or_ignored() -> None:
    assert validate_exploration(0.5) == 0.5
    assert validate_exploration(1) == EXPLORATION_MAX
    assert validate_exploration(0) == EXPLORATION_MIN
    assert validate_exploration(7.5) == EXPLORATION_MAX
    unusable: list[object] = [None, True, "0.5", float("nan"), float("inf"), [], {}]
    for value in unusable:
        assert validate_exploration(value) is None


def test_cooldown_keeps_the_newest_distinct_lines() -> None:
    recent: list[str] = []
    for identifier in ("a", "b", "c", "a", "d", "e", "f"):
        recent = push_recent(identifier, recent)
    assert recent == ["f", "e", "d", "a", "c"]
    assert len(recent) == COOLDOWN


def test_saved_cooldown_survives_unreadable_storage() -> None:
    assert validate_recent(["a", "bad id", 3, "a", "b"]) == ["a", "b"]
    assert validate_recent([f"line-{index}" for index in range(9)]) == [
        f"line-{index}" for index in range(COOLDOWN)
    ]
    unusable: list[object] = [None, {}, "a", 7]
    for value in unusable:
        assert validate_recent(value) == []


def test_sides_constant() -> None:
    assert SIDES == ("w", "b")
