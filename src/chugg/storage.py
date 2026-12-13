"""Browser repository: validation precedes one synchronous atomic IDB mutation."""

import json
from collections.abc import Callable
from typing import TypedDict, cast

from chugg.browser import Host, ProxyFactory
from chugg.models import Backup, DrillResult, LineProgress, Preferences
from chugg.progress import (
    BACKUP_VERSION,
    DEFAULT_PREFERENCES,
    merge_progress,
    now_ms,
    parse_backup,
    record_result,
    validate_preferences,
    with_schedule,
)
from chugg.sampling import push_recent, validate_exploration, validate_recent


class Snapshot(TypedDict):
    # Results and the spaced-repetition schedule per [lineId, side].
    progress: list[LineProgress]
    preferences: Preferences | None
    # The home screen's variety slider; None until the user first moves it.
    exploration: float | None
    # Newest-first ids of the lines just played, so the cooldown survives a reload.
    recent: list[str]


def normalize(stored: dict[str, object]) -> Snapshot:
    """Sanitize what IndexedDB holds; records saved before scheduling derive a schedule."""
    return {
        "progress": [
            with_schedule(row) for row in cast(list[LineProgress], stored.get("progress") or [])
        ],
        "preferences": cast(Preferences | None, stored.get("preferences")),
        "exploration": validate_exploration(stored.get("exploration")),
        "recent": validate_recent(stored.get("recent")),
    }


class Repository:
    def __init__(self, host: Host, proxy: ProxyFactory) -> None:
        self.host = host
        self.proxy = proxy

    async def snapshot(self) -> Snapshot:
        return normalize(cast(dict[str, object], json.loads(await self.host.snapshot())))

    async def mutate(self, operation: Callable[[Snapshot], Snapshot]) -> Snapshot:
        def apply(text: str) -> str:
            return json.dumps(operation(normalize(cast(dict[str, object], json.loads(text)))))

        callback = self.proxy(apply)
        try:
            return cast(Snapshot, json.loads(await self.host.transact(callback)))
        finally:
            callback.destroy()

    async def record(self, *results: DrillResult) -> Snapshot:
        """Save completed drills and their new schedules in one transaction."""

        def apply(snapshot: Snapshot) -> Snapshot:
            rows = {(row["lineId"], row["side"]): row for row in snapshot["progress"]}
            for result in results:
                key = result["lineId"], result["side"]
                rows[key] = record_result(result, rows.get(key))
            return {**snapshot, "progress": list(rows.values())}

        return await self.mutate(apply)

    async def remember_recent(self, line_id: str) -> Snapshot:
        """Put a just-started line on the cooldown."""

        def apply(snapshot: Snapshot) -> Snapshot:
            return {**snapshot, "recent": push_recent(line_id, snapshot["recent"])}

        return await self.mutate(apply)

    async def save_exploration(self, exploration: float) -> Snapshot:
        value = validate_exploration(exploration)
        if value is None:
            raise ValueError("Invalid exploration share.")
        return await self.mutate(lambda snapshot: {**snapshot, "exploration": value})

    async def save_preferences(self, preferences: Preferences) -> None:
        validated = validate_preferences(preferences)
        await self.mutate(lambda snapshot: {**snapshot, "preferences": validated})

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
            # The cooldown and the slider are device-local; backups carry neither.
            return {
                **snapshot,
                "progress": list(rows.values()),
                "preferences": snapshot["preferences"] or backup["preferences"],
            }

        return await self.mutate(apply)
