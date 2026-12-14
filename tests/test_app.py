"""The whole App against an in-memory host: the feed, its schedule, and reloads."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import cast

import pytest
from fakes import FakeHost, Proxy, drain

from chugg.app import App
from chugg.catalog import openings
from chugg.models import LineProgress
from chugg.progress import now_ms
from chugg.schedule import DAY, MINUTE
from chugg.ui_types import is_action

LEGACY = json.loads((Path(__file__).parent / "fixtures/legacy-backup.json").read_text())
TOTAL = len(openings) * 2


@pytest.fixture(autouse=True)
def quick_timers(monkeypatch: pytest.MonkeyPatch) -> None:
    sleep = asyncio.sleep

    async def instant(delay: float, result: object = None) -> object:
        return await sleep(0, result)

    monkeypatch.setattr(asyncio, "sleep", instant)


def run[T](host: FakeHost, steps: Callable[[App], Awaitable[T]]) -> T:
    async def main() -> T:
        app = App(host, Proxy)
        await app.initialize()
        await drain(app)
        return await steps(app)

    return asyncio.run(main())


async def play(app: App, *, mistakes: int = 0) -> None:
    """Start the feed's next drill and play it through, with this many wrong moves first."""
    app.dispatch("start", "")
    while (drill := app.drill) and not drill.done:
        await drain(app)
        if drill.done or drill.introducing or not drill.own_turn:
            continue
        expected = drill.line["moves"][drill.ply]
        if mistakes:
            mistakes -= 1
            wrong = next(
                move.uci()
                for move in drill.board.legal_moves
                if move.uci() != expected and not move.promotion
            )
            app.dispatch("move", wrong)
        app.dispatch("move", expected)
    await drain(app)


def status(host: FakeHost) -> str:
    return host.markup.split('class="history-status" aria-live="polite">')[1].split("<")[0]


def records(host: FakeHost) -> list[LineProgress]:
    return cast(list[LineProgress], host.stored["progress"])


def test_a_missed_drill_is_scheduled_back_and_survives_a_reload() -> None:
    host = FakeHost("null")

    async def steps(app: App) -> None:
        assert status(host) == f"{TOTAL} new drills to come."
        await play(app, mistakes=1)
        app.dispatch("practice", "")

    run(host, steps)
    [saved] = records(host)
    assert saved["lastMistakes"] == 1 and saved["box"] == 0
    assert saved["dueAt"] == saved["lastCompletedAt"] <= now_ms()
    # A reload reads the schedule back: the missed drill is due for review.
    run(host, lambda app: drain(app))
    assert status(host) == f"1 review due and {TOTAL - 1} new drills to come."
    assert 'data-action="reset-history"' not in host.markup
    assert not is_action("reset-history")


def test_a_clean_drill_is_not_due_again_straight_away() -> None:
    host = FakeHost("null")
    run(host, lambda app: play(app))
    [saved] = records(host)
    assert saved["box"] == 1 and saved["dueAt"] == saved["lastCompletedAt"] + 10 * MINUTE
    run(host, lambda app: drain(app))
    assert status(host) == f"{TOTAL - 1} new drills to come."


def test_version_one_records_on_the_device_derive_their_schedule() -> None:
    host = FakeHost("null")
    # As database version 1 stored them: no schedule, plus main's retired draw tally.
    host.stored = {
        "progress": LEGACY["progress"],
        "preferences": LEGACY["preferences"],
        "sampled": {"italian-game-giuoco-piano:w": 2, "italian-game-giuoco-piano:b": 2},
    }
    run(host, lambda app: drain(app))
    # Both clean records are long past their 10-minute box 1 wait.
    assert status(host) == f"2 reviews due and {TOTAL - 2} new drills to come."
    run(host, lambda app: play(app))
    # Any write stores every record with its schedule.
    assert all("box" in row and "dueAt" in row for row in records(host))


def test_the_feed_never_runs_out() -> None:
    host = FakeHost("null")
    later = now_ms() + DAY
    host.stored = {
        "progress": [
            {
                "lineId": line["id"],
                "side": side,
                "completions": 3,
                "cleanCompletions": 3,
                "lastCompletedAt": now_ms() - MINUTE,
                "lastMistakes": 0,
                "lastHints": 0,
                "box": 3,
                "dueAt": later + index,
            }
            for index, (line, side) in enumerate(
                (line, side) for line in openings for side in ("w", "b")
            )
        ],
        "preferences": None,
    }

    async def steps(app: App) -> None:
        assert status(host) == "You’re all caught up. Chugg will review the drills closest to due."
        start = host.markup.split('data-action="start"')[1].split(">")[0]
        assert "disabled" not in start
        # Everything seen, nothing due: the closest to due comes up early, again and again.
        for _ in range(TOTAL + 5):
            app.dispatch("start", "")
            assert app.drill
            app.dispatch("practice", "")
        await drain(app)

    run(host, steps)


def shell_claim(drill: dict[str, object] | None, results: list[dict[str, int]]) -> str:
    line = openings[0]
    return json.dumps(
        {
            "drawn": {"lineId": line["id"], "side": "w", "moves": line["moves"]},
            "drill": drill,
            "results": results,
            "queue": [],
            "delay": None,
        }
    )


def test_a_drill_finished_in_the_shell_is_saved_with_its_schedule() -> None:
    at = now_ms() - 5000
    # The player finished the shell's drill with a mistake, then went back home, then
    # replayed it cleanly and left that run unfinished before Python took over.
    host = FakeHost(
        shell_claim(
            {
                "ply": 1,
                "selected": None,
                "hints": 0,
                "mistakes": 0,
                "moveMistakes": 0,
                "hint": False,
                "message": "Your move.",
                "introducing": False,
            },
            [{"mistakes": 1, "hints": 0, "completedAt": at}],
        )
    )
    run(host, lambda app: drain(app))
    [saved] = records(host)
    assert (saved["lineId"], saved["side"]) == (openings[0]["id"], "w")
    assert (saved["completions"], saved["box"], saved["dueAt"]) == (1, 0, at)


def test_a_finished_shell_drill_is_saved_once() -> None:
    line = openings[0]
    at = now_ms() - 5000
    done: dict[str, object] = {
        "ply": len(line["moves"]),
        "selected": None,
        "hints": 1,
        "mistakes": 0,
        "moveMistakes": 0,
        "hint": False,
        "message": "Correct.",
        "introducing": False,
    }
    host = FakeHost(shell_claim(done, [{"mistakes": 0, "hints": 1, "completedAt": at}]))

    async def steps(app: App) -> None:
        assert app.drill and app.drill.done
        app.dispatch("start", "")
        await drain(app)

    run(host, steps)
    [saved] = records(host)
    assert saved["completions"] == 1 and saved["lastHints"] == 1 and saved["box"] == 0
