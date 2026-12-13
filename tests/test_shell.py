import asyncio
import json
from collections.abc import Callable
from typing import cast

import chess
import pytest

from chugg import shell
from chugg.app import App
from chugg.browser import Proxy as HostProxy
from chugg.catalog import openings
from chugg.models import OpeningLine, Side
from chugg.sampling import EXPLORATION_MIN, SIDES, sample_key
from chugg.trainer import Drill, position_at
from chugg.views import PIECES, trainer

TOTAL = len(openings) * len(SIDES)


@pytest.mark.parametrize("line", openings, ids=[row["id"] for row in openings])
def test_items_match_python_rules_at_every_ply(line: OpeningLine) -> None:
    item = shell.item(line, "b")
    assert item and item["side"] == "b" and item["line"]["moves"] == line["moves"]
    assert len(item["boards"]) == len(line["moves"]) + 1
    assert len(item["legal"]) == len(item["san"]) == len(line["moves"])
    for ply in range(len(line["moves"]) + 1):
        board = position_at(line["moves"], ply)
        text = item["boards"][ply]
        for square in chess.SQUARES:
            piece = board.piece_at(square)
            index = (7 - chess.square_rank(square)) * 8 + chess.square_file(square)
            assert text[index] == (piece.symbol() if piece else ".")
        if ply < len(line["moves"]):
            assert sorted(item["legal"][ply]) == sorted(move.uci() for move in board.legal_moves)
            drill = Drill(line, "w" if ply % 2 == 0 else "b", ply=ply, introducing=False)
            assert item["san"][ply] == drill.hint_san


def test_lines_with_a_possible_promotion_are_left_to_python() -> None:
    line: OpeningLine = {
        "id": "test-promotion",
        "familyId": "test",
        "family": "Test",
        "name": "Test promotion",
        "eco": "A00",
        "moves": ["a2a4", "b7b5", "a4b5", "a7a6", "b5a6", "c8b7", "a6b7", "g7g6", "b7a8q"],
        "popularity": 1.0,
        "description": "",
    }
    assert shell.item(line) is None
    assert shell.prepared(line, "w", EXPLORATION_MIN, TOTAL)["item"] is None
    first = shell.static("release", [line, *openings[:1]], EXPLORATION_MIN, TOTAL)["item"]
    assert first and first["line"]["id"] == openings[0]["id"]


def test_static_data_is_the_likeliest_first_draw_and_inlines_safely() -> None:
    data = shell.static("abc", openings, EXPLORATION_MIN, TOTAL)
    item = data["item"]
    assert item and item["side"] is None
    assert item["line"]["id"] == max(openings, key=lambda row: row["popularity"])["id"]
    assert data["format"] == shell.FORMAT and data["release"] == "abc"
    assert data["pieces"] == PIECES and set(data["icons"]) == set(shell.ICON_SIZES)
    assert (
        'data-action="start"' in data["home"]
        and "disabled" not in data["home"].split('data-action="start"')[1].split(">")[0]
    )
    markup = shell.script(data)
    body = markup.removeprefix('<script type="application/json" id="chugg-shell">')
    body = body.removesuffix("</script>")
    assert "<" not in body and json.loads(body) == data


def test_parse_rejects_malformed_state() -> None:
    assert shell.parse("null") is None
    assert shell.parse("not json") is None
    assert shell.parse("[]") is None
    state = shell.parse(
        json.dumps(
            {
                "drawn": "x",
                "drill": [],
                "queue": [["menu", ""], ["bad"], [1, 2], "x"],
                "delay": 99,
                "exploration": 3,
            }
        )
    )
    assert state == {
        "drawn": None,
        "drill": None,
        "exploration": None,
        "queue": [["menu", ""]],
        "delay": None,
    }
    state = shell.parse(json.dumps({"queue": [], "delay": 0.4, "exploration": "1"}))
    assert state and state["delay"] == 0.4 and state.get("exploration") == "1"


def shell_state(drill: dict[str, object] | None, **drawn: object) -> shell.ShellState:
    line = openings[0]
    text = json.dumps(
        {
            "drawn": {"lineId": line["id"], "side": "w", "moves": line["moves"], **drawn},
            "drill": drill,
            "queue": [],
            "delay": None,
        }
    )
    state = shell.parse(text)
    assert state
    return state


def test_drawn_line_must_match_this_catalog() -> None:
    line = openings[0]
    assert shell.drawn_line(shell_state(None), openings) == (line, "w")
    assert shell.drawn_line(shell_state(None, side="x"), openings) is None
    assert shell.drawn_line(shell_state(None, lineId="gone"), openings) is None
    assert shell.drawn_line(shell_state(None, moves=["e2e4"]), openings) is None


def test_adopt_continues_the_shell_drill() -> None:
    line = openings[0]
    state = shell_state(
        {
            "ply": 2,
            "selected": line["moves"][2][:2],
            "hints": 1,
            "mistakes": 3,
            "moveMistakes": 2,
            "hint": True,
            "message": "Wrong line: play Nf3.",
            "introducing": False,
        }
    )
    drill = shell.adopt(state, line, "w")
    assert drill
    assert (drill.ply, drill.hints, drill.mistakes, drill.move_mistakes) == (2, 1, 3, 2)
    assert drill.hint and drill.message == "Wrong line: play Nf3." and not drill.introducing
    assert drill.selected == line["moves"][2][:2]
    # A square that isn't the player's own piece is never restored as a selection.
    state["drill"] = cast(
        shell.ShellDrill, {**cast(dict[str, object], state["drill"]), "selected": "e7"}
    )
    adopted = shell.adopt(state, line, "w")
    assert adopted and adopted.selected is None
    for bad in [{"ply": 99}, {"ply": -1}, {"hints": True}, {"mistakes": "1"}]:
        state["drill"] = cast(shell.ShellDrill, {**cast(dict[str, object], state["drill"]), **bad})
        assert shell.adopt(state, line, "w") is None
    assert shell.adopt(shell_state(None), line, "w") is None


class Proxy:
    def __init__(self, callback: Callable[..., object]) -> None:
        self.callback = callback

    def __call__(self, *args: object) -> object:
        return self.callback(*args)

    def destroy(self) -> None:
        pass


class FakeHost:
    def __init__(self, claim: str) -> None:
        self.claimed = claim
        self.stored: dict[str, object] = {"progress": [], "preferences": None, "sampled": {}}
        self.markup = ""
        self.prepared: list[shell.Prepared] = []
        self.bound = False

    def render(self, markup: str, focus: str) -> None:
        self.markup = markup

    def bind(self, callback: HostProxy) -> None:
        self.bound = True

    async def snapshot(self) -> str:
        return json.dumps(self.stored)

    async def transact(self, callback: HostProxy) -> str:
        result = cast(str, cast(Proxy, callback)(json.dumps(self.stored)))
        self.stored = json.loads(result)
        return result

    def download(self, contents: str, filename: str) -> None:
        pass

    async def persist(self) -> bool:
        return False

    def environment(self) -> str:
        return json.dumps({"standalone": False, "android": False, "online": True})

    def date(self, timestamp: int) -> str:
        return ""

    def scroll(self) -> None:
        pass

    async def update(self) -> None:
        pass

    def claim(self) -> str:
        claimed, self.claimed = self.claimed, "null"
        return claimed

    def prepare(self, data: str) -> None:
        self.prepared.append(json.loads(data))


def start(host: FakeHost) -> App:
    async def main() -> App:
        app = App(host, Proxy)
        await app.initialize()
        await asyncio.gather(*app.tasks)
        return app

    return asyncio.run(main())


@pytest.mark.parametrize("side", ["w", "b"])
def test_python_takes_over_the_shell_drill_and_counts_its_draw(side: Side) -> None:
    line = openings[0]
    ply = 0 if side == "w" else 1
    drill = {
        "ply": ply,
        "selected": None,
        "hints": 0,
        "mistakes": 1,
        "moveMistakes": 1,
        "hint": False,
        "message": "Wrong line. Try again.",
        "introducing": False,
    }
    host = FakeHost(
        json.dumps(
            {
                "drawn": {"lineId": line["id"], "side": side, "moves": line["moves"]},
                "drill": drill,
                "queue": [["menu", ""]],
                "delay": None,
            }
        )
    )
    app = start(host)
    assert host.bound and app.drill and app.drill.side == side and app.drill.mistakes == 1
    expected = Drill(line, side, ply=ply, mistakes=1, move_mistakes=1, introducing=False)
    expected.message = "Wrong line. Try again."
    assert trainer(expected) in host.markup
    # The queued menu tap is answered once Python is live.
    assert app.dialog == "menu"
    assert host.stored["sampled"] == {sample_key(line["id"], side): 1}
    assert host.stored["recent"] == [line["id"]]
    # The next visit's drill was drawn from the updated history.
    prepared = host.prepared[-1]
    assert prepared["item"] and prepared["item"]["side"] in SIDES
    assert prepared["item"]["line"]["id"] != line["id"]
    assert 'data-action="start"' in prepared["home"]


def test_without_a_shell_python_starts_on_the_home_screen() -> None:
    host = FakeHost("null")
    app = start(host)
    assert host.bound and app.drill is None and app.ready
    assert shell.home(EXPLORATION_MIN, TOTAL) in host.markup
    assert len(host.prepared) == 1
