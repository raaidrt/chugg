import json
from pathlib import Path
from typing import cast

import pytest

from chugg.models import DrillResult, LineProgress
from chugg.progress import (
    MAX_BACKUP_BYTES,
    MAX_COUNT,
    merge_progress,
    parse_backup,
    record_result,
    skip_progress,
    validate_preferences,
    with_schedule,
)
from chugg.schedule import BOX_INTERVALS, MAX_BOX, SKIP_DELAY

LEGACY = (Path(__file__).parent / "fixtures/legacy-backup.json").read_text()


def result(**changes: object) -> DrillResult:
    return cast(
        DrillResult,
        {
            "lineId": "italian-main",
            "side": "w",
            "mistakes": 0,
            "hints": 0,
            "completedAt": 1700000000000,
            **changes,
        },
    )


def backup(**changes: object) -> str:
    parsed = cast(dict[str, object], json.loads(LEGACY))
    return json.dumps({**parsed, **changes})


def current(**changes: object) -> str:
    """A version 2 backup: parsed records carry their schedule."""
    return backup(version=2, **changes)


def test_legacy_backup_roundtrip_and_idempotent_merge() -> None:
    parsed = parse_backup(LEGACY)
    assert parsed["version"] == 2
    assert parsed["preferences"] == {"side": "b", "familyId": "sicilian"}
    for row in parsed["progress"]:
        assert merge_progress(None, row) == row
        assert merge_progress(row, row) == row
    assert parse_backup(json.dumps(parsed)) == parsed


def test_counters_clean_recalls_and_latest_details() -> None:
    previous = record_result(result(), None)
    current = record_result(result(hints=1, completedAt=1700000000100), previous)
    assert (current["completions"], current["cleanCompletions"], current["lastHints"]) == (2, 1, 1)
    older = record_result(result(), current)
    assert older["lastHints"] == 1 and older["lastCompletedAt"] == 1700000000100
    capped = record_result(
        result(), {**previous, "completions": MAX_COUNT, "cleanCompletions": MAX_COUNT}
    )
    assert capped["completions"] == capped["cleanCompletions"] == MAX_COUNT


def test_merge_maxima_and_local_wins_ties() -> None:
    local = record_result(result(mistakes=2, completedAt=1700000001000), None)
    incoming: LineProgress = {
        **local,
        "completions": 8,
        "cleanCompletions": 5,
        "lastCompletedAt": 1700000000000,
        "lastMistakes": 0,
    }
    merged = merge_progress(local, incoming)
    assert merged == {**local, "completions": 8, "cleanCompletions": 5}
    assert (
        merge_progress(local, {**incoming, "lastCompletedAt": local["lastCompletedAt"]})[
            "lastMistakes"
        ]
        == 2
    )


def test_version_1_records_derive_a_schedule_from_their_last_attempt() -> None:
    clean, struggled = parse_backup(LEGACY)["progress"]
    # Clean last time: box 1, due one interval after that attempt.
    assert (clean["box"], clean["dueAt"]) == (1, clean["lastCompletedAt"] + BOX_INTERVALS[1])
    legacy = json.loads(LEGACY)
    legacy["progress"][1]["lastHints"] = 1
    struggled = parse_backup(json.dumps(legacy))["progress"][1]
    # A hint last time: box 0, due straight away.
    assert (struggled["box"], struggled["dueAt"]) == (0, struggled["lastCompletedAt"])
    # Records already stored in IndexedDB version 1 are upgraded the same way on read.
    stored = cast(LineProgress, {**legacy["progress"][1]})
    assert with_schedule(stored) == struggled
    assert with_schedule(struggled) is struggled


def test_version_2_backups_keep_the_schedule() -> None:
    row = {**parse_backup(LEGACY)["progress"][0], "box": 5, "dueAt": 1700100000000}
    parsed = parse_backup(backup(version=2, progress=[row]))
    assert parsed["progress"] == [row]
    # A version 2 record must carry its schedule, and a version 1 record must not.
    legacy = {key: value for key, value in row.items() if key not in ("box", "dueAt")}
    with pytest.raises(ValueError, match="Invalid progress"):
        parse_backup(backup(version=2, progress=[legacy]))
    with pytest.raises(ValueError, match="Invalid progress"):
        parse_backup(backup(version=1, progress=[row]))
    for changes in ({"box": MAX_BOX + 1}, {"box": -1}, {"box": 1.5}, {"dueAt": 2**53}):
        with pytest.raises(ValueError, match="Invalid progress"):
            parse_backup(backup(version=2, progress=[{**row, **changes}]))


def test_clean_recalls_climb_the_boxes_and_misses_reset_them() -> None:
    record = record_result(result(), None)
    assert (record["box"], record["dueAt"]) == (1, 1700000000000 + BOX_INTERVALS[1])
    for box in range(2, MAX_BOX + 3):
        record = record_result(result(completedAt=1700000000000 + box), record)
        assert record["box"] == min(box, MAX_BOX)
    assert record["dueAt"] == record["lastCompletedAt"] + BOX_INTERVALS[MAX_BOX]
    for miss in ({"mistakes": 1}, {"hints": 1}):
        missed = record_result(result(completedAt=1750000000000, **miss), record)
        assert (missed["box"], missed["dueAt"]) == (0, 1750000000000)
    # An attempt older than the saved one adds to the counters but keeps the schedule.
    older = record_result(result(mistakes=4, completedAt=1600000000000), record)
    assert (older["box"], older["dueAt"]) == (record["box"], record["dueAt"])
    assert older["completions"] == record["completions"] + 1


def test_a_skip_defers_without_counting() -> None:
    record = record_result(result(mistakes=1), None)
    later = 1700000005000
    skipped = skip_progress(record, later)
    assert skipped == {**record, "dueAt": later + SKIP_DELAY}
    # Skipping never pulls a drill that is further out back in.
    far: LineProgress = {**record, "box": 6, "dueAt": later + BOX_INTERVALS[6]}
    assert skip_progress(far, later) == far


def test_merge_takes_the_schedule_with_the_latest_attempt() -> None:
    local = record_result(result(), None)
    newer = record_result(result(mistakes=1, completedAt=1700000009000), local)
    assert merge_progress(local, newer)["box"] == 0
    assert merge_progress(newer, local)["box"] == 0
    assert merge_progress(local, newer)["dueAt"] == newer["dueAt"]


@pytest.mark.parametrize(
    "changes",
    [
        {"side": "x"},
        {"lineId": "../evil"},
        {"cleanCompletions": 3},
        {"lastHints": 0.5},
        {"lastMistakes": 2**53 - 1},
        {"lastCompletedAt": 99999999999999},
        {"extra": True},
        {"completions": True},
        {"completions": 0},
        {"completions": -1},
    ],
)
def test_invalid_record_rejected(changes: dict[str, object]) -> None:
    row = parse_backup(LEGACY)["progress"][0]
    with pytest.raises(ValueError, match="Invalid progress"):
        parse_backup(current(progress=[{**row, **changes}]))


@pytest.mark.parametrize(
    "text, message",
    [
        (backup(version=3), "supported"),
        (backup(version="2"), "supported"),
        (backup(version=True), "supported"),
        ("{", "valid JSON"),
        (backup(preferences={"side": "w", "familyId": ""}), "preferences"),
        (backup(preferences={"side": "random", "familyId": "all"}), "preferences"),
        (" " * (MAX_BACKUP_BYTES + 1), "too large"),
        (current(progress=[{"invalid": 1}] * 10001), "supported"),
        (backup(exportedAt=float("nan")), "valid JSON"),
    ],
)
def test_invalid_backup_rejected(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_backup(text)


def test_duplicate_keys_and_whole_document_validation() -> None:
    row = parse_backup(LEGACY)["progress"][0]
    with pytest.raises(ValueError, match="duplicate"):
        parse_backup(current(progress=[row, row]))
    with pytest.raises(ValueError, match="Invalid progress"):
        parse_backup(current(progress=[row, {**row, "lineId": "new", "completions": -1}]))
    assert validate_preferences({"side": "w", "familyId": "all"}) == {
        "side": "w",
        "familyId": "all",
    }
    # "any" is the unfiltered feed; older backups only ever carry "w" or "b".
    assert validate_preferences({"side": "any", "familyId": "sicilian-defense"})["side"] == "any"
    unknown = {**row, "lineId": "future.line:42"}
    assert parse_backup(current(progress=[unknown]))["progress"][0]["lineId"] == unknown["lineId"]


def test_integral_json_floats_keep_javascript_integer_display() -> None:
    row = parse_backup(LEGACY)["progress"][0]
    parsed = parse_backup(
        current(
            progress=[{**row, "completions": 2.0, "lastHints": 0.0}], exportedAt=1700000000000.0
        )
    )
    assert type(parsed["progress"][0]["completions"]) is int
    assert type(parsed["progress"][0]["lastHints"]) is int
    assert type(parsed["exportedAt"]) is int
