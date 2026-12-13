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
    def legacy(self) -> Awaitable[None]: ...
    def setting(self, key: str) -> Awaitable[str]: ...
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
    await repository.record({**result(), "mistakes": 1})
    saved = (await repository.snapshot())["progress"][0]
    assert saved["box"] == 0 and saved["dueAt"] == saved["lastCompletedAt"]
    text = await repository.export()
    assert json.loads(text)["version"] == 2
    await controls.reset()
    await repository.import_text(text)
    assert (await repository.snapshot())["progress"] == [saved]
    checks.append("Completions save their schedule; version 2 backups carry and restore it")
    await repository.record_skip("italian-main", "w", 1700000000000)
    skipped = (await repository.snapshot())["progress"][0]
    assert skipped["completions"] == 1 and skipped["box"] == 0
    assert skipped["dueAt"] > saved["dueAt"]
    checks.append("A skip defers a drill without counting a completion or a miss")
    await controls.reset()
    await controls.legacy()
    upgraded = (await repository.snapshot())["progress"]
    assert upgraded[0]["box"] == 0 and upgraded[0]["dueAt"] == 1700000000000
    assert json.loads(await controls.setting("sampled")) is None
    checks.append("Upgrading a version 1 database keeps its records and drops the draw tally")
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
    checks.append("The recent-line cooldown survives a reload, library picks included")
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
