"""Browser repository: validation precedes one synchronous atomic IDB mutation."""

import json
from collections.abc import Callable
from typing import TypedDict, cast

from chugg.browser import Host, ProxyFactory
from chugg.models import Backup, DrillResult, LineProgress, Preferences, Side
from chugg.progress import (
    BACKUP_VERSION,
    DEFAULT_PREFERENCES,
    merge_progress,
    now_ms,
    parse_backup,
    record_result,
    skip_progress,
    validate_preferences,
    with_schedule,
)
from chugg.sampling import push_recent, validate_exploration, validate_recent


class Snapshot(TypedDict):
    # Results and the spaced-repetition schedule per [itemId, side].
    progress: list[LineProgress]
    # Feed filters; None until the user picks one or a backup restores them.
    preferences: Preferences | None
    # The Popular..Random slider value.
    exploration: float
    # Most recently started line ids, newest first, for the cooldown.
    recent: list[str]


def stored_preferences(value: object) -> Preferences | None:
    try:
        return validate_preferences(value)
    except ValueError:
        return None


def normalize(stored: dict[str, object]) -> Snapshot:
    """Device-local settings are sanitized on every read; bad values fall back to defaults."""
    return {
        # Records written before scheduling (database version 1) derive their schedule.
        "progress": [
            with_schedule(row) for row in cast(list[LineProgress], stored.get("progress") or [])
        ],
        "preferences": stored_preferences(stored.get("preferences")),
        "exploration": validate_exploration(stored.get("exploration")),
        "recent": validate_recent(stored.get("recent")),
    }


def parse(text: str) -> Snapshot:
    return normalize(cast(dict[str, object], json.loads(text)))


class Repository:
    def __init__(self, host: Host, proxy: ProxyFactory) -> None:
        self.host = host
        self.proxy = proxy

    async def snapshot(self) -> Snapshot:
        return parse(await self.host.snapshot())

    async def mutate(self, operation: Callable[[Snapshot], Snapshot]) -> Snapshot:
        def apply(text: str) -> str:
            return json.dumps(operation(parse(text)))

        callback = self.proxy(apply)
        try:
            return parse(await self.host.transact(callback))
        finally:
            callback.destroy()

    async def record(self, result: DrillResult) -> Snapshot:
        def apply(snapshot: Snapshot) -> Snapshot:
            key = result["lineId"], result["side"]
            previous = next(
                (row for row in snapshot["progress"] if (row["lineId"], row["side"]) == key), None
            )
            saved = record_result(result, previous)
            return {
                **snapshot,
                "progress": [
                    row for row in snapshot["progress"] if (row["lineId"], row["side"]) != key
                ]
                + [saved],
            }

        return await self.mutate(apply)

    async def record_recent(self, line_id: str) -> Snapshot:
        """Put a just-started item on the cooldown."""
        return await self.mutate(
            lambda snapshot: {**snapshot, "recent": push_recent(line_id, snapshot["recent"])}
        )

    async def record_skip(self, line_id: str, side: Side, now: int | None = None) -> Snapshot:
        """Defer a skipped drill without counting a completion or a miss.

        A drill never completed has no schedule to defer; the cooldown already holds it.
        """
        at = now_ms() if now is None else now

        def apply(snapshot: Snapshot) -> Snapshot:
            return {
                **snapshot,
                "progress": [
                    skip_progress(row, at)
                    if (row["lineId"], row["side"]) == (line_id, side)
                    else row
                    for row in snapshot["progress"]
                ],
            }

        return await self.mutate(apply)

    async def save_preferences(self, preferences: Preferences) -> Snapshot:
        validated = validate_preferences(preferences)
        return await self.mutate(lambda snapshot: {**snapshot, "preferences": validated})

    async def save_exploration(self, exploration: float) -> Snapshot:
        value = validate_exploration(exploration)
        return await self.mutate(lambda snapshot: {**snapshot, "exploration": value})

    async def export(self) -> str:
        snapshot = await self.snapshot()
        backup: Backup = {
            "app": "chugg",
            "version": BACKUP_VERSION,
            "exportedAt": now_ms(),
            "preferences": snapshot["preferences"] or DEFAULT_PREFERENCES.copy(),
            "progress": snapshot["progress"],
        }
        return json.dumps(backup, indent=2, ensure_ascii=False)

    async def import_text(self, text: str) -> Snapshot:
        backup = parse_backup(text)

        def apply(snapshot: Snapshot) -> Snapshot:
            rows = {(row["lineId"], row["side"]): row for row in snapshot["progress"]}
            for incoming in backup["progress"]:
                key = incoming["lineId"], incoming["side"]
                rows[key] = merge_progress(rows.get(key), incoming)
            # The cooldown and slider are device-local; backups carry neither.
            return {
                **snapshot,
                "progress": list(rows.values()),
                "preferences": snapshot["preferences"] or backup["preferences"],
            }

        return await self.mutate(apply)
