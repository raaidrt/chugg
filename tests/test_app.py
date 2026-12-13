"""The controller against an in-memory stand-in for host.js and its IndexedDB stores."""

import asyncio
import json
from collections.abc import Callable
from typing import cast

from chugg.app import App
from chugg.catalog import openings
from chugg.progress import now_ms
from chugg.sampling import EXPLORATION_MIN
from chugg.schedule import DAY, SKIP_DELAY

SETTINGS = ("preferences", "exploration", "recent")


class FakeProxy:
    def __init__(self, callback: Callable[..., object]) -> None:
        self.callback = callback

    def __call__(self, *args: object) -> object:
        return self.callback(*args)

    def destroy(self) -> None:
        pass


class FakeHost:
    """Mirrors host.js: settings keys read as null when absent and are written unless null."""

    def __init__(self) -> None:
        self.progress: dict[tuple[str, str], dict[str, object]] = {}
        self.settings: dict[str, object] = {}
        self.markup = ""

    def stored(self) -> str:
        return json.dumps(
            {
                "progress": list(self.progress.values()),
                **{key: self.settings.get(key) for key in SETTINGS},
            }
        )

    def render(self, markup: str, focus: str) -> None:
        self.markup = markup

    def bind(self, callback: object) -> None:
        pass

    async def snapshot(self) -> str:
        return self.stored()

    async def transact(self, callback: object) -> str:
        result = cast(
            dict[str, object], json.loads(cast(str, cast(FakeProxy, callback)(self.stored())))
        )
        for row in cast(list[dict[str, object]], result["progress"]):
            self.progress[(cast(str, row["lineId"]), cast(str, row["side"]))] = row
        for key in SETTINGS:
            if result.get(key) is not None:
                self.settings[key] = result[key]
        return json.dumps(result)

    def download(self, contents: str, filename: str) -> None:
        pass

    async def persist(self) -> bool:
        return False

    def environment(self) -> str:
        return json.dumps({"standalone": False, "android": False, "online": True})

    def date(self, timestamp: int) -> str:
        return str(timestamp)

    def scroll(self) -> None:
        pass

    async def update(self) -> None:
        pass


async def launch(host: FakeHost) -> App:
    app = App(host, FakeProxy)
    await app.initialize()
    return app


async def settle(app: App) -> None:
    """Finish pending storage writes; drill timers are cancelled rather than waited out."""
    app.cancel_timer()
    while app.tasks:
        await asyncio.gather(*app.tasks, return_exceptions=True)


def test_variety_slider_survives_a_reload() -> None:
    async def scenario() -> None:
        host = FakeHost()
        app = await launch(host)
        assert app.exploration == EXPLORATION_MIN
        app.dispatch("exploration", "1")
        await settle(app)
        assert host.settings["exploration"] == 1
        reloaded = await launch(host)
        assert reloaded.exploration == 1
        assert 'value="1"' in host.markup
        # Out-of-range or garbage values never reach storage.
        reloaded.dispatch("exploration", "nan")
        reloaded.dispatch("exploration", "9")
        await settle(reloaded)
        assert host.settings["exploration"] == 1

    asyncio.run(scenario())


def test_cooldown_survives_a_reload() -> None:
    async def scenario() -> None:
        host = FakeHost()
        app = await launch(host)
        app.dispatch("start", "")
        await settle(app)
        assert app.drill
        first = app.drill.item["id"]
        picked = next(row["id"] for row in openings if row["id"] != first)
        app.dispatch("start", picked)
        await settle(app)
        reloaded = await launch(host)
        assert reloaded.recent_ids == [picked, first]
        # Starting a drill is not practice: nothing is recorded until it is completed.
        assert host.progress == {}
        assert 'data-action="reset-history"' not in host.markup

    asyncio.run(scenario())


def test_feed_filters_are_saved_preferences_that_drive_the_draw() -> None:
    async def scenario() -> None:
        host = FakeHost()
        app = await launch(host)
        assert 'data-action="feed-family"' in host.markup
        app.dispatch("feed-family", "sicilian-defense")
        app.dispatch("feed-side", "b")
        await settle(app)
        assert host.settings["preferences"] == {"side": "b", "familyId": "sicilian-defense"}
        reloaded = await launch(host)
        sicilian = [row for row in openings if row["familyId"] == "sicilian-defense"]
        assert f"{len(sicilian)} new drills to come." in host.markup
        for _ in range(3 * len(sicilian)):
            reloaded.dispatch("start", "")
            assert reloaded.drill
            assert reloaded.drill.item["meta"]["familyId"] == "sicilian-defense"
            assert reloaded.drill.side == "b"
        # Invalid choices are ignored rather than saved.
        reloaded.dispatch("feed-family", "not-a-family")
        reloaded.dispatch("feed-side", "x")
        await settle(reloaded)
        assert host.settings["preferences"] == {"side": "b", "familyId": "sicilian-defense"}

    asyncio.run(scenario())


def stored(line_id: str, side: str, **changes: object) -> dict[str, object]:
    return {
        "lineId": line_id,
        "side": side,
        "completions": 1,
        "cleanCompletions": 1,
        "lastCompletedAt": now_ms() - DAY,
        "lastMistakes": 0,
        "lastHints": 0,
        **changes,
    }


def test_a_fully_practiced_feed_never_runs_out() -> None:
    async def scenario() -> None:
        host = FakeHost()
        sicilian = [row["id"] for row in openings if row["familyId"] == "sicilian-defense"]
        future = now_ms() + 30 * DAY
        for line_id in sicilian:
            host.progress[(line_id, "w")] = stored(line_id, "w", box=7, dueAt=future)
        host.settings["preferences"] = {"side": "w", "familyId": "sicilian-defense"}
        app = await launch(host)
        assert "all caught up" in host.markup
        assert 'class="primary-button start-button"' in host.markup
        assert "disabled" not in host.markup.split('data-action="start"')[1].split(">")[0]
        for _ in range(10):
            app.dispatch("start", "")
            assert app.drill and app.drill.item["id"] in sicilian and app.drill.side == "w"
        # Widening the feed brings the unseen Black drills in as new ones.
        app.dispatch("practice", "")
        app.dispatch("feed-side", "any")
        await settle(app)
        assert f"{len(sicilian)} new drills to come." in host.markup

    asyncio.run(scenario())


def test_completions_schedule_reviews_and_survive_a_reload() -> None:
    async def scenario() -> None:
        host = FakeHost()
        app = await launch(host)
        assert f"{len(openings) * 2} new drills to come." in host.markup
        app.dispatch("start", "italian-game-giuoco-piano")
        assert app.drill
        drill = app.drill
        drill.mistakes = 1
        await app.save(drill)
        await settle(app)
        record = next(iter(host.progress.values()))
        assert record["box"] == 0
        app.dispatch("practice", "")
        assert "1 review due and" in host.markup
        reloaded = await launch(host)
        assert reloaded.progress[0]["box"] == 0
        assert "1 review due and" in host.markup

    asyncio.run(scenario())


def test_records_saved_before_scheduling_still_resolve() -> None:
    async def scenario() -> None:
        host = FakeHost()
        # Database version 1 records have no schedule; one was missed, one was clean.
        host.progress[("italian-game-giuoco-piano", "w")] = stored(
            "italian-game-giuoco-piano", "w", lastMistakes=2, cleanCompletions=0
        )
        host.progress[("london-system", "b")] = stored("london-system", "b")
        app = await launch(host)
        boxes = {row["lineId"]: row["box"] for row in app.progress}
        assert boxes == {"italian-game-giuoco-piano": 0, "london-system": 1}
        assert "2 reviews due and" in host.markup
        # The next write stores them with their schedule.
        await app.repository.record_recent("london-system")
        assert all("dueAt" in row for row in host.progress.values())

    asyncio.run(scenario())


def test_skip_defers_a_drill_without_counting_a_miss() -> None:
    async def scenario() -> None:
        host = FakeHost()
        line_id = "italian-game-giuoco-piano"
        due = now_ms() - DAY
        host.progress[(line_id, "w")] = stored(line_id, "w", box=3, dueAt=due)
        app = await launch(host)
        app.dispatch("start", line_id)
        assert app.drill
        app.drill.side = "w"
        app.dispatch("skip", "")
        await settle(app)
        assert app.drill and app.drill.item["id"] != line_id
        record = host.progress[(line_id, "w")]
        assert record["box"] == 3 and record["completions"] == 1
        assert cast(int, record["dueAt"]) >= now_ms() + SKIP_DELAY - 60_000
        # Skipping a drill that was never completed only moves the feed on.
        before = dict(host.progress)
        skipped = app.drill.item["id"]
        app.dispatch("skip", "")
        await settle(app)
        assert host.progress == before
        assert app.drill and app.drill.item["id"] != skipped

    asyncio.run(scenario())


def test_unknown_saved_family_falls_back_to_every_opening() -> None:
    async def scenario() -> None:
        host = FakeHost()
        # The original TypeScript app's backups used family ids this catalog doesn't have.
        host.settings["preferences"] = {"side": "any", "familyId": "sicilian"}
        app = await launch(host)
        assert app.feed_family == "all"
        assert f"{len(openings) * 2} new drills to come." in host.markup

    asyncio.run(scenario())


def test_corrupt_settings_fall_back_to_defaults() -> None:
    async def scenario() -> None:
        host = FakeHost()
        host.settings.update(preferences={"side": "sideways"}, exploration="loud", recent=[1, "ok"])
        app = await launch(host)
        assert app.exploration == EXPLORATION_MIN
        assert app.recent_ids == ["ok"]
        assert app.preferences == {"side": "any", "familyId": "all"}

    asyncio.run(scenario())
