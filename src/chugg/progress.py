"""Backup validation (versions 1 and 2) and pure, conservative progress transformations."""

import json
import re
from time import time
from typing import NoReturn, TypeGuard, cast

from chugg.models import Backup, DrillResult, LineProgress, Preferences
from chugg.schedule import BOX_INTERVALS, MAX_BOX, due_at, legacy_box, next_box, skipped_due

MAX_BACKUP_BYTES = 2 * 1024 * 1024
MAX_RECORDS = 10_000
MAX_COUNT = 1_000_000_000
DEFAULT_PREFERENCES: Preferences = {"side": "any", "familyId": "all"}
BACKUP_VERSION = 2
# Version 1 records carry only these keys; version 2 adds the schedule.
LEGACY_KEYS = frozenset(
    {
        "lineId",
        "side",
        "completions",
        "cleanCompletions",
        "lastCompletedAt",
        "lastMistakes",
        "lastHints",
    }
)
RECORD_KEYS = LEGACY_KEYS | {"box", "dueAt"}


def now_ms() -> int:
    return int(time() * 1000)


def valid_id(value: object) -> TypeGuard[str]:
    return (
        isinstance(value, str)
        and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,159}", value) is not None
    )


def integer(value: object, maximum: int = MAX_COUNT) -> TypeGuard[int]:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 <= value <= maximum
        and value == int(value)
    )


def timestamp(value: object) -> TypeGuard[int]:
    return integer(value, now_ms() + 86_400_000)


def mapping(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict) and all(
        isinstance(key, str) for key in cast(dict[object, object], value)
    )


def validate_preferences(value: object) -> Preferences:
    if (
        not mapping(value)
        or set(value) != {"side", "familyId"}
        or value["side"] not in ("w", "b", "any")
        or not valid_id(value["familyId"])
    ):
        raise ValueError("Invalid backup preferences.")
    return cast(Preferences, value)


def with_schedule(record: LineProgress) -> LineProgress:
    """Fill in the schedule of a record saved before scheduling existed (database v1)."""
    if "box" in record and "dueAt" in record:
        return record
    box = legacy_box(record["lastMistakes"], record["lastHints"])
    return {**record, "box": box, "dueAt": due_at(box, record["lastCompletedAt"])}


def validate_progress(value: object, version: int = BACKUP_VERSION) -> LineProgress:
    if not mapping(value) or frozenset(value) != (LEGACY_KEYS if version == 1 else RECORD_KEYS):
        raise ValueError("Invalid progress record in backup.")
    if (
        not valid_id(value["lineId"])
        or value["side"] not in ("w", "b")
        or not integer(value["completions"])
        or value["completions"] < 1
        or not integer(value["cleanCompletions"])
        or value["cleanCompletions"] > value["completions"]
        or not timestamp(value["lastCompletedAt"])
        or not integer(value["lastMistakes"])
        or not integer(value["lastHints"])
        or (
            version != 1
            and (
                not integer(value["box"], MAX_BOX)
                # A due date lies at most one full interval past the timestamp allowance.
                or not integer(value["dueAt"], now_ms() + 86_400_000 + BOX_INTERVALS[-1])
            )
        )
    ):
        raise ValueError("Invalid progress record in backup.")
    record = cast(LineProgress, value)
    # JavaScript treats 1 and 1.0 identically; normalize integral JSON numbers for Python UI text.
    normalized: LineProgress = {
        **record,
        "completions": int(record["completions"]),
        "cleanCompletions": int(record["cleanCompletions"]),
        "lastCompletedAt": int(record["lastCompletedAt"]),
        "lastMistakes": int(record["lastMistakes"]),
        "lastHints": int(record["lastHints"]),
    }
    if version == 1:
        return with_schedule(normalized)
    return {**normalized, "box": int(record["box"]), "dueAt": int(record["dueAt"])}


def reject_constant(value: str) -> NoReturn:
    raise ValueError(value)


def parse_backup(text: str) -> Backup:
    if len(text.encode("utf-8")) > MAX_BACKUP_BYTES:
        raise ValueError("This backup is too large. Choose a file smaller than 2 MB.")
    try:
        parsed: object = json.loads(text, parse_constant=reject_constant)
    except ValueError:
        raise ValueError("This file is not valid JSON. Choose a Chugg backup.") from None
    if (
        not mapping(parsed)
        or set(parsed) != {"app", "version", "exportedAt", "preferences", "progress"}
        or parsed["app"] != "chugg"
        or isinstance(parsed["version"], bool)
        or parsed["version"] not in (1, BACKUP_VERSION)
        or not timestamp(parsed["exportedAt"])
        or not isinstance(parsed["progress"], list)
        or len(cast(list[object], parsed["progress"])) > MAX_RECORDS
    ):
        raise ValueError("This is not a supported Chugg backup (version 1 or 2).")
    prefs = validate_preferences(parsed["preferences"])
    version = int(cast(int, parsed["version"]))
    records = [validate_progress(row, version) for row in cast(list[object], parsed["progress"])]
    seen: set[tuple[str, str]] = set()
    for row in records:
        key = row["lineId"], row["side"]
        if key in seen:
            raise ValueError(
                "This backup contains duplicate progress records. Nothing was imported."
            )
        seen.add(key)
    # Version 1 backups are upgraded on the way in, so callers only ever see version 2.
    return {
        "app": "chugg",
        "version": 2,
        "exportedAt": int(parsed["exportedAt"]),
        "preferences": prefs,
        "progress": records,
    }


def record_result(result: DrillResult, previous: LineProgress | None) -> LineProgress:
    if (
        not valid_id(result["lineId"])
        or result["side"] not in ("w", "b")
        or not integer(result["mistakes"])
        or not integer(result["hints"])
        or not timestamp(result["completedAt"])
    ):
        raise ValueError("Invalid drill result.")
    if not previous or result["completedAt"] >= previous["lastCompletedAt"]:
        box = next_box(previous["box"] if previous else 0, result["mistakes"], result["hints"])
        latest = {
            "lastCompletedAt": result["completedAt"],
            "lastMistakes": result["mistakes"],
            "lastHints": result["hints"],
            "box": box,
            "dueAt": due_at(box, result["completedAt"]),
        }
    else:
        # An attempt older than the saved one (a clock change) only adds to the counters.
        latest = {
            key: previous[key]
            for key in ("lastCompletedAt", "lastMistakes", "lastHints", "box", "dueAt")
        }
    return cast(
        LineProgress,
        {
            "lineId": result["lineId"],
            "side": result["side"],
            "completions": min(MAX_COUNT, (previous["completions"] if previous else 0) + 1),
            "cleanCompletions": min(
                MAX_COUNT,
                (previous["cleanCompletions"] if previous else 0)
                + int(result["mistakes"] == 0 and result["hints"] == 0),
            ),
            **latest,
        },
    )


def skip_progress(record: LineProgress, now: int) -> LineProgress:
    """A skip defers the drill without counting a completion or a miss."""
    return {**record, "dueAt": skipped_due(record["dueAt"], now)}


def merge_progress(local: LineProgress | None, incoming: LineProgress) -> LineProgress:
    # The latest attempt supplies its details and the schedule that attempt produced.
    latest = (
        local if local and local["lastCompletedAt"] >= incoming["lastCompletedAt"] else incoming
    )
    return {
        **latest,
        "completions": max(local["completions"] if local else 0, incoming["completions"]),
        "cleanCompletions": max(
            local["cleanCompletions"] if local else 0, incoming["cleanCompletions"]
        ),
    }
