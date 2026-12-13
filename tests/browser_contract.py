"""Run inside real browser CPython/IndexedDB on a dedicated test origin."""

import asyncio
import json
from collections.abc import Awaitable
from pathlib import Path
from typing import Protocol

from chugg.app import App
from chugg.models import DrillResult
from chugg.sampling import EXPLORATION_MIN
from chugg.storage import Repository


class Controls(Protocol):
    def reset(self) -> Awaitable[None]: ...
    def failWrites(self, enabled: bool) -> None: ...
    def unavailable(self, enabled: bool) -> None: ...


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

    async def reload() -> App:
        # A fresh controller reading IndexedDB is what a page reload runs.
        app = App(repository.host, repository.proxy)
        await app.initialize()
        return app

    async def settle(app: App) -> None:
        app.cancel_timer()
        while app.tasks:
            await asyncio.gather(*app.tasks, return_exceptions=True)

    await controls.reset()
    assert await repository.snapshot() == {
        "progress": [],
        "preferences": None,
        "sampled": {},
        "exploration": EXPLORATION_MIN,
        "recent": [],
    }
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
    assert len((await repository.snapshot())["progress"]) == 2
    checks.append("Backups exported by the original TypeScript app import unchanged")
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
    await asyncio.gather(*(repository.record_sample("italian-main", "w") for _ in range(6)))
    await repository.record_sample("italian-main", "b")
    await repository.record_sample("sicilian-main", "b")
    tally = {"italian-main:w": 6, "italian-main:b": 1, "sicilian-main:b": 1}
    assert (await repository.snapshot())["sampled"] == tally
    await repository.record(result())
    await repository.import_text(await repository.export())
    assert (await repository.snapshot())["sampled"] == tally
    checks.append("Draws are tallied per side; progress writes and backups leave them intact")
    assert (await repository.reset_samples())["sampled"] == {}
    assert (await repository.snapshot())["sampled"] == {}
    assert len((await repository.snapshot())["progress"]) == 1
    checks.append("Reset clears the sampling history without touching practice progress")
    await controls.reset()
    app = await reload()
    app.dispatch("exploration", "1")
    await settle(app)
    assert (await reload()).exploration == 1
    assert (await repository.snapshot())["exploration"] == 1
    checks.append("The variety slider survives a reload")
    app.dispatch("start", "")
    await settle(app)
    assert app.drill
    drawn = app.drill.item["id"]
    app.dispatch("start", "sicilian-defense-najdorf-variation")
    await settle(app)
    recent = (await reload()).recent_ids
    assert recent[0] == "sicilian-defense-najdorf-variation" and drawn in recent
    assert sum((await repository.snapshot())["sampled"].values()) == 1
    checks.append("The recent-line cooldown survives a reload; library picks join it uncounted")
    app.dispatch("feed-family", "french-defense")
    app.dispatch("feed-side", "b")
    await settle(app)
    feed = await reload()
    assert feed.preferences == {"side": "b", "familyId": "french-defense"}
    feed.dispatch("start", "")
    await settle(feed)
    assert feed.drill and feed.drill.item["meta"]["familyId"] == "french-defense"
    assert feed.drill.side == "b"
    checks.append("Family and side feed filters persist as preferences and drive new drills")
    feed.dispatch("reset-history", "")
    await settle(feed)
    after = await repository.snapshot()
    assert after["sampled"] == {} and after["recent"] == [] and after["exploration"] == 1
    checks.append("Reset clears the cooldown with the history, keeping the slider and filters")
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
