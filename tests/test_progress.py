import json
from pathlib import Path
from typing import cast

import pytest

from chugg.models import DrillResult, LineProgress
from chugg.progress import (
    BACKUP_VERSION,
    MAX_BACKUP_BYTES,
    MAX_COUNT,
    merge_progress,
    now_ms,
    parse_backup,
    record_result,
    validate_preferences,
    with_schedule,
)
from chugg.schedule import BOX_INTERVALS, DAY, MAX_BOX, MINUTE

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


def version_two(**changes: object) -> str:
    parsed = parse_backup(LEGACY)
    return json.dumps({**parsed, **changes})


def test_legacy_backup_roundtrip_and_idempotent_merge() -> None:
    parsed = parse_backup(LEGACY)
    assert parsed["version"] == BACKUP_VERSION == 2
    assert parsed["preferences"] == {"side": "b", "familyId": "sicilian"}
    for row in parsed["progress"]:
        assert merge_progress(None, row) == row
        assert merge_progress(row, row) == row
    # Re-exported as version 2, the schedule round-trips unchanged.
    assert parse_backup(json.dumps(parsed)) == parsed


def test_version_one_records_derive_a_schedule_from_their_last_attempt() -> None:
    rows = {(row["lineId"], row["side"]): row for row in parse_backup(LEGACY)["progress"]}
    clean = rows["italian-game-giuoco-piano", "b"]
    assert (clean["box"], clean["dueAt"]) == (1, clean["lastCompletedAt"] + 10 * MINUTE)
    legacy = cast(dict[str, object], json.loads(LEGACY))
    row = cast(list[dict[str, object]], legacy["progress"])[0]
    missed = parse_backup(backup(progress=[{**row, "lastMistakes": 2}]))["progress"][0]
    hinted = parse_backup(backup(progress=[{**row, "lastHints": 1}]))["progress"][0]
    for record in (missed, hinted):
        assert (record["box"], record["dueAt"]) == (0, record["lastCompletedAt"])
    # Version 1 records can't carry a schedule, and version 2 records must.
    with pytest.raises(ValueError, match="Invalid progress"):
        parse_backup(backup(progress=[{**row, "box": 3, "dueAt": 1}]))
    with pytest.raises(ValueError, match="Invalid progress"):
        parse_backup(version_two(progress=[row]))


def test_stored_records_keep_a_readable_schedule_and_derive_a_broken_one() -> None:
    record = record_result(result(), None)
    assert with_schedule(record) == record
    legacy = cast(dict[str, object], {**record})
    del legacy["box"], legacy["dueAt"]
    assert with_schedule(cast(LineProgress, legacy)) == record
    derived = {**record, "box": 1, "dueAt": record["lastCompletedAt"] + BOX_INTERVALS[1]}
    unreadable: list[dict[str, object]] = [
        {"box": MAX_BOX + 1},
        {"box": "2"},
        {"dueAt": -1},
        {"dueAt": None},
    ]
    for broken in unreadable:
        assert with_schedule(cast(LineProgress, {**record, "box": 5, **broken})) == derived
    floats = cast(LineProgress, {**record, "box": 4.0, "dueAt": 5.0})
    assert with_schedule(floats) == {**record, "box": 4, "dueAt": 5}


def test_clean_runs_climb_the_boxes_and_a_miss_drops_to_zero() -> None:
    record = record_result(result(), None)
    assert (record["box"], record["dueAt"]) == (1, 1700000000000 + BOX_INTERVALS[1])
    record = record_result(result(completedAt=1700000001000), record)
    assert (record["box"], record["dueAt"]) == (2, 1700000001000 + BOX_INTERVALS[2])
    missed = record_result(result(mistakes=1, completedAt=1700000002000), record)
    assert (missed["box"], missed["dueAt"]) == (0, 1700000002000)
    hinted = record_result(result(hints=1, completedAt=1700000002000), record)
    assert hinted["box"] == 0
    # An attempt older than the saved one counts, but can't rewrite the schedule.
    older = record_result(result(mistakes=1, completedAt=1600000000000), record)
    assert (older["box"], older["dueAt"], older["completions"]) == (2, record["dueAt"], 3)
    # A version 1 record (no schedule) continues from its derived box.
    legacy = cast(dict[str, object], {**record_result(result(), None)})
    del legacy["box"], legacy["dueAt"]
    upgraded = record_result(result(completedAt=1700000003000), cast(LineProgress, legacy))
    assert upgraded["box"] == 2


def test_merge_takes_the_schedule_from_the_latest_attempt() -> None:
    local = record_result(result(completedAt=1700000000000), None)
    incoming = record_result(result(mistakes=1, completedAt=1700000005000), None)
    assert merge_progress(local, incoming)["box"] == 0
    assert merge_progress(incoming, local)["box"] == 0
    assert merge_progress(None, local) == local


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
        parse_backup(version_two(progress=[{**row, **changes}]))
    legacy = {key: value for key, value in row.items() if key not in ("box", "dueAt")}
    with pytest.raises(ValueError, match="Invalid progress"):
        parse_backup(backup(progress=[{**legacy, **changes}]))


@pytest.mark.parametrize(
    "changes",
    [
        {"box": -1},
        {"box": MAX_BOX + 1},
        {"box": 1.5},
        {"box": True},
        {"dueAt": "soon"},
        {"dueAt": -1},
        {"dueAt": 2**60},
    ],
)
def test_invalid_schedule_rejected(changes: dict[str, object]) -> None:
    row = parse_backup(LEGACY)["progress"][0]
    with pytest.raises(ValueError, match="Invalid progress"):
        parse_backup(version_two(progress=[{**row, **changes}]))
    far = now_ms() + DAY + BOX_INTERVALS[-1] - MINUTE
    assert (
        parse_backup(version_two(progress=[{**row, "dueAt": far}]))["progress"][0]["dueAt"] == far
    )


@pytest.mark.parametrize(
    "text, message",
    [
        (backup(version=3), "supported"),
        (backup(version=0), "supported"),
        (backup(version=True), "supported"),
        ("{", "valid JSON"),
        (backup(preferences={"side": "w", "familyId": ""}), "preferences"),
        (" " * (MAX_BACKUP_BYTES + 1), "too large"),
        (backup(progress=[{"invalid": 1}] * 10001), "supported"),
        (backup(exportedAt=float("nan")), "valid JSON"),
    ],
)
def test_invalid_backup_rejected(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_backup(text)


def test_duplicate_keys_and_whole_document_validation() -> None:
    row = parse_backup(LEGACY)["progress"][0]
    with pytest.raises(ValueError, match="duplicate"):
        parse_backup(version_two(progress=[row, row]))
    with pytest.raises(ValueError, match="Invalid progress"):
        parse_backup(version_two(progress=[row, {**row, "lineId": "new", "completions": -1}]))
    assert validate_preferences({"side": "w", "familyId": "all"}) == {
        "side": "w",
        "familyId": "all",
    }
    unknown = {**row, "lineId": "future.line:42"}
    assert (
        parse_backup(version_two(progress=[unknown]))["progress"][0]["lineId"] == unknown["lineId"]
    )


def test_integral_json_floats_keep_javascript_integer_display() -> None:
    row = parse_backup(LEGACY)["progress"][0]
    parsed = parse_backup(
        version_two(
            progress=[{**row, "completions": 2.0, "lastHints": 0.0}], exportedAt=1700000000000.0
        )
    )
    assert type(parsed["progress"][0]["completions"]) is int
    assert type(parsed["progress"][0]["lastHints"]) is int
    assert type(parsed["exportedAt"]) is int
