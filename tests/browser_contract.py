"""Run inside real browser CPython/IndexedDB on a dedicated test origin."""

import asyncio
import json
from collections.abc import Awaitable
from pathlib import Path
from typing import Protocol, cast

from chugg.models import DrillResult, LineProgress
from chugg.progress import now_ms
from chugg.schedule import BOX_INTERVALS
from chugg.storage import Repository


class Controls(Protocol):
    def reset(self) -> Awaitable[None]: ...
    def failWrites(self, enabled: bool) -> None: ...
    def unavailable(self, enabled: bool) -> None: ...
    def seedVersion1(self, records: str, settings: str) -> Awaitable[None]: ...
    def raw(self) -> Awaitable[str]: ...


def find(rows: list[LineProgress], line_id: str, side: str) -> LineProgress:
    return next(row for row in rows if (row["lineId"], row["side"]) == (line_id, side))


async def run(repository: Repository, controls: Controls) -> str:
    checks: list[str] = []

    def result(index: int = 0) -> DrillResult:
        return {
            "lineId": "italian-main",
            "side": "w",
            "mistakes": 0,
            "hints": 0,
            "completedAt": 1700000000000 + index,
        }

    await controls.reset()
    assert await repository.snapshot() == {
        "progress": [],
        "preferences": None,
        "exploration": None,
        "recent": [],
    }
    assert json.loads(await controls.raw())["version"] == 2
    await repository.save_preferences({"side": "b", "familyId": "sicilian"})
    assert (await repository.snapshot())["preferences"] == {"side": "b", "familyId": "sicilian"}
    checks.append("Fresh defaults and preferences persist in IndexedDB")
    await asyncio.gather(*(repository.record(result(index)) for index in range(12)))
    saved = (await repository.snapshot())["progress"][0]
    assert saved["completions"] == saved["cleanCompletions"] == 12
    assert saved["lastCompletedAt"] == 1700000000011
    checks.append("Twelve concurrent completions preserve every increment")
    await repository.record({**result(), "side": "b", "mistakes": 2})
    await repository.record({**result(), "lineId": "sicilian-main", "hints": 1})
    assert len((await repository.snapshot())["progress"]) == 3
    checks.append("Line and side records remain separate; mistakes and hints prevent clean recalls")
    text = await repository.export()
    original = await repository.snapshot()
    await controls.reset()
    await repository.import_text(text)
    await repository.import_text(text)
    assert await repository.snapshot() == original
    checks.append("Export/import roundtrip restores preferences; repeat import is idempotent")
    await repository.record({**result(1000), "mistakes": 3})
    await repository.save_preferences({"side": "w", "familyId": "all"})
    await repository.import_text(text)
    after = await repository.snapshot()
    white = next(
        row for row in after["progress"] if row["lineId"] == "italian-main" and row["side"] == "w"
    )
    assert white["completions"] == 13 and white["lastMistakes"] == 3
    assert after["preferences"] == {"side": "w", "familyId": "all"}
    checks.append("Older snapshots preserve newer local attempts and device preferences")
    await controls.reset()
    legacy = Path("/app/legacy-backup.json").read_text()
    await repository.import_text(legacy)
    imported = (await repository.snapshot())["progress"]
    assert len(imported) == 2
    # Version 1 backups have no schedule: both clean last attempts derive box 1.
    for row in imported:
        assert (row["box"], row["dueAt"]) == (1, row["lastCompletedAt"] + BOX_INTERVALS[1])
    checks.append(
        "Version 1 backups from the original TypeScript app import with a derived schedule"
    )
    before = await repository.snapshot()
    try:
        await repository.import_text(legacy.replace('"lastHints": 0', '"lastHints": -1'))
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid backup accepted")
    assert await repository.snapshot() == before
    checks.append("Invalid later records leave the entire database unchanged")
    await controls.reset()
    controls.failWrites(True)
    try:
        try:
            await repository.import_text(legacy)
        except Exception:
            pass
        else:
            raise AssertionError("Expected settings write failure")
    finally:
        controls.failWrites(False)
    assert (await repository.snapshot())["progress"] == []
    checks.append("A settings write failure rolls back progress writes in the same transaction")
    await controls.reset()
    now = now_ms()
    await repository.record({**result(), "completedAt": now, "mistakes": 1})
    await repository.record({**result(), "completedAt": now, "side": "b"})
    await repository.record({**result(), "completedAt": now - 10, "lineId": "sicilian-main"})
    await repository.record({**result(), "completedAt": now, "lineId": "sicilian-main"})
    rows = (await repository.snapshot())["progress"]
    missed, clean = find(rows, "italian-main", "w"), find(rows, "italian-main", "b")
    twice = find(rows, "sicilian-main", "w")
    assert (missed["box"], missed["dueAt"]) == (0, now)
    assert (clean["box"], clean["dueAt"]) == (1, now + BOX_INTERVALS[1])
    assert (twice["box"], twice["dueAt"]) == (2, now + BOX_INTERVALS[2])
    stored = cast(list[LineProgress], json.loads(await controls.raw())["progress"])
    assert sorted(stored, key=str) == sorted(rows, key=str)
    checks.append("Completions save their schedule per line and side; a miss drops to box 0")
    text = await repository.export()
    backup = json.loads(text)
    assert backup["version"] == 2
    assert all({"box", "dueAt"} <= set(row) for row in backup["progress"])
    await controls.reset()
    await repository.import_text(text)
    await repository.import_text(text)
    assert sorted((await repository.snapshot())["progress"], key=str) == sorted(rows, key=str)
    await repository.record({**result(), "completedAt": now + 1})
    await repository.import_text(text)
    # The newer local clean run keeps its schedule over the backup's older miss.
    assert find((await repository.snapshot())["progress"], "italian-main", "w")["box"] == 1
    checks.append("Version 2 backups carry the schedule and restore it; newer local runs win")
    await controls.reset()
    old = 1700000000000
    legacy_rows = [
        {
            "lineId": line_id,
            "side": side,
            "completions": 2,
            "cleanCompletions": 1,
            "lastCompletedAt": old,
            "lastMistakes": mistakes,
            "lastHints": 0,
        }
        for line_id, side, mistakes in [("italian-main", "w", 1), ("sicilian-main", "b", 0)]
    ]
    await controls.seedVersion1(
        json.dumps(legacy_rows),
        json.dumps(
            {"sampled": {"italian-main:w": 2}, "recent": ["italian-main"], "exploration": 0.5}
        ),
    )
    upgraded = await repository.snapshot()
    raw = json.loads(await controls.raw())
    assert raw["version"] == 2 and "sampled" not in raw["settings"]
    assert upgraded["recent"] == ["italian-main"] and upgraded["exploration"] == 0.5
    missed = find(upgraded["progress"], "italian-main", "w")
    kept = find(upgraded["progress"], "sicilian-main", "b")
    assert (missed["box"], missed["dueAt"], missed["completions"]) == (0, old, 2)
    assert (kept["box"], kept["dueAt"]) == (1, old + BOX_INTERVALS[1])
    await repository.remember_recent("ruy-lopez-main")
    rewritten = cast(list[dict[str, object]], json.loads(await controls.raw())["progress"])
    assert all("box" in row and "dueAt" in row for row in rewritten)
    checks.append(
        "Upgrading a version 1 database keeps its records, derives their schedule, "
        "and drops the draw tally"
    )
    await controls.reset()
    await repository.save_exploration(0.6)
    await repository.save_exploration(1.0)
    await repository.remember_recent("italian-main")
    await repository.remember_recent("sicilian-main")
    await repository.remember_recent("ruy-lopez-main")
    saved = await repository.snapshot()
    assert saved["exploration"] == 1.0
    assert saved["recent"] == ["ruy-lopez-main", "sicilian-main", "italian-main"]
    await repository.record(result())
    await repository.import_text(await repository.export())
    after = await repository.snapshot()
    assert after["exploration"] == 1.0 and after["recent"] == saved["recent"]
    checks.append("Variety slider and cooldown persist; progress writes and backups keep them")
    controls.unavailable(True)
    try:
        for operation in (repository.snapshot(), repository.record(result())):
            try:
                await operation
            except Exception:
                pass
            else:
                raise AssertionError("Unavailable storage silently accepted")
    finally:
        controls.unavailable(False)
    checks.append("Unavailable storage rejects reads and writes")
    return json.dumps(checks)
