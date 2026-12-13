"""The controller against an in-memory stand-in for host.js and its IndexedDB stores."""

import asyncio
import json
from collections.abc import Callable
from typing import cast

from chugg.app import App
from chugg.catalog import openings
from chugg.sampling import EXPLORATION_MIN, sample_key

SETTINGS = ("preferences", "sampled", "exploration", "recent")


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


def test_cooldown_survives_a_reload_and_resets_with_history() -> None:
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
        # Only the sampled draw is tallied; the library pick only joins the cooldown.
        assert sum(reloaded.sampled.values()) == 1
        reloaded.dispatch("reset-history", "")
        await settle(reloaded)
        assert (await launch(host)).recent_ids == []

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
        assert f"All {len(sicilian)} drills can still come up." in host.markup
        for _ in range(len(sicilian)):
            reloaded.dispatch("start", "")
            assert reloaded.drill
            assert reloaded.drill.item["meta"]["familyId"] == "sicilian-defense"
            assert reloaded.drill.side == "b"
        await settle(reloaded)
        assert sum(reloaded.sampled.values()) == len(sicilian)
        assert all(key.endswith(":b") for key in reloaded.sampled)
        # Invalid choices are ignored rather than saved.
        reloaded.dispatch("feed-family", "not-a-family")
        reloaded.dispatch("feed-side", "x")
        await settle(reloaded)
        assert host.settings["preferences"] == {"side": "b", "familyId": "sicilian-defense"}

    asyncio.run(scenario())


def test_exhausted_filtered_feed_points_at_reset_or_filters() -> None:
    async def scenario() -> None:
        host = FakeHost()
        sicilian = [row["id"] for row in openings if row["familyId"] == "sicilian-defense"]
        host.settings["sampled"] = {sample_key(line_id, "w"): 2 for line_id in sicilian}
        host.settings["preferences"] = {"side": "w", "familyId": "sicilian-defense"}
        app = await launch(host)
        assert "Every drill in this feed has had its turn" in host.markup
        app.dispatch("start", "")
        assert app.drill is None
        # Widening the feed brings the other side back.
        app.dispatch("feed-side", "any")
        await settle(app)
        assert "Every drill in this feed" not in host.markup
        app.dispatch("start", "")
        assert app.drill and app.drill.side == "b"

    asyncio.run(scenario())


def test_unknown_saved_family_falls_back_to_every_opening() -> None:
    async def scenario() -> None:
        host = FakeHost()
        # The original TypeScript app's backups used family ids this catalog doesn't have.
        host.settings["preferences"] = {"side": "any", "familyId": "sicilian"}
        app = await launch(host)
        assert app.feed_family == "all"
        assert f"All {len(openings) * 2} drills can still come up." in host.markup

    asyncio.run(scenario())


def test_corrupt_settings_fall_back_to_defaults() -> None:
    async def scenario() -> None:
        host = FakeHost()
        host.settings.update(
            preferences={"side": "sideways"}, exploration="loud", recent=[1, "ok"], sampled=[]
        )
        app = await launch(host)
        assert app.exploration == EXPLORATION_MIN
        assert app.recent_ids == ["ok"]
        assert app.preferences == {"side": "any", "familyId": "all"}
        assert app.sampled == {}

    asyncio.run(scenario())
