"""Static data for the JavaScript shell that plays the first drill while Python boots.

Python owns every chess rule, so the shell never computes one: each ply's board, legal
moves, and expected-move SAN are pre-computed here, at build time for a first visit and in
the browser for the next visit. The shell only compares strings and renders the same
markup as ``views.trainer``; ``adopt`` turns its state back into a ``Drill`` at handoff.
"""

import json
from collections.abc import Sequence
from typing import NotRequired, TypedDict, cast

import chess

from chugg import views
from chugg.models import OpeningLine, Side
from chugg.progress import now_ms
from chugg.sampling import SIDES
from chugg.trainer import Drill

# Bump when the item layout or the shell's state format changes.
FORMAT = 1
# At most this many completed runs are taken from the shell (each replay adds one).
MAX_RESULTS = 50
# The board-only icons the trainer view uses, at the sizes it renders them.
ICON_SIZES = {"X": 20, "List": 20, "Lightbulb": 17, "RotateCcw": 16, "ArrowRight": 18}


class ShellLine(TypedDict):
    id: str
    name: str
    eco: str
    moves: list[str]


class Item(TypedDict):
    line: ShellLine
    # None lets the shell assign a random side, as every new drill does.
    side: Side | None
    # One 64-character board per ply, a8..h8 down to a1..h1, "." for an empty square.
    boards: list[str]
    # Every legal move in UCI at each ply, and the SAN of the expected move there.
    legal: list[list[str]]
    san: list[str]


class Prepared(TypedDict):
    item: Item | None
    home: str


class Static(Prepared):
    format: int
    release: str
    pieces: dict[str, str]
    icons: dict[str, str]


class Drawn(TypedDict):
    lineId: str
    side: Side
    moves: list[str]


class ShellDrill(TypedDict):
    ply: int
    selected: str | None
    hints: int
    mistakes: int
    moveMistakes: int
    hint: bool
    message: str
    introducing: bool


class ShellResult(TypedDict):
    """A run of the drawn drill the shell saw through to the end, for Python to save."""

    mistakes: int
    hints: int
    completedAt: int


class ShellState(TypedDict):
    drawn: Drawn | None
    drill: ShellDrill | None
    # Completed runs of the drawn drill (a replay adds another), oldest first.
    results: list[ShellResult]
    exploration: NotRequired[str | None]
    queue: list[list[str]]
    # Seconds left on the shell's pending intro or reply timer.
    delay: float | None


def board_text(board: chess.Board) -> str:
    return "".join(
        (piece.symbol() if (piece := board.piece_at(chess.square(file, rank))) else ".")
        for rank in range(7, -1, -1)
        for file in range(8)
    )


def item(line: OpeningLine, side: Side | None = None) -> Item | None:
    """Every ply of a line, or None if the shell can't play it (it has no promotion picker)."""
    moves = line["moves"]
    boards: list[str] = []
    legal: list[list[str]] = []
    san: list[str] = []
    board = chess.Board()
    for ply in range(len(moves) + 1):
        boards.append(board_text(board))
        if ply == len(moves):
            break
        options = list(board.legal_moves)
        if any(move.promotion for move in options):
            return None
        legal.append([move.uci() for move in options])
        expected = board.parse_uci(moves[ply])
        san.append(board.san(expected))
        board.push(expected)
    return {
        "line": {"id": line["id"], "name": line["name"], "eco": line["eco"], "moves": moves},
        "side": side,
        "boards": boards,
        "legal": legal,
        "san": san,
    }


def home(exploration: float, due: int, new: int, *, ready: bool = True) -> str:
    """The home screen, exactly as ``App.render`` draws it with no notices."""
    return (
        '<div class="app-shell" data-training="false">'
        + views.home(ready, exploration, due, new)
        + '<div class="update-notice"></div></div>'
    )


def prepared(
    line: OpeningLine | None, side: Side, exploration: float, due: int, new: int
) -> Prepared:
    """The next visit's first drill, drawn now by the real scheduler, and its home screen."""
    return {"item": item(line, side) if line else None, "home": home(exploration, due, new)}


def static(release: str, lines: Sequence[OpeningLine], exploration: float, new: int) -> Static:
    """The first visit's data: the line a fresh scheduler is most likely to draw."""
    first = next(
        (
            found
            for line in sorted(lines, key=lambda row: -row["popularity"])
            if (found := item(line))
        ),
        None,
    )
    return {
        "format": FORMAT,
        "release": release,
        "item": first,
        "home": home(exploration, 0, new),
        "pieces": views.PIECES,
        "icons": {name: views.icon(name, size) for name, size in ICON_SIZES.items()},
    }


def script(data: Static) -> str:
    # "<" never appears raw, so the JSON can't end its <script> element early.
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return f'<script type="application/json" id="chugg-shell">{text}</script>'


def count(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 10_000:
        return value
    return None


def timestamp(value: object) -> int | None:
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and value == int(value)
        and 0 < value <= now_ms() + 86_400_000
    ):
        return int(value)
    return None


def results(value: object) -> list[ShellResult]:
    """The shell's completed runs; any malformed one is dropped rather than saved."""
    if not isinstance(value, list):
        return []
    runs: list[ShellResult] = []
    for entry in cast(list[object], value)[:MAX_RESULTS]:
        if not isinstance(entry, dict):
            continue
        run = cast(dict[str, object], entry)
        mistakes, hints = count(run.get("mistakes")), count(run.get("hints"))
        at = timestamp(run.get("completedAt"))
        if mistakes is not None and hints is not None and at is not None:
            runs.append({"mistakes": mistakes, "hints": hints, "completedAt": at})
    return runs


def parse(text: str) -> ShellState | None:
    """The shell's state at handoff; anything malformed is treated as no shell at all."""
    try:
        value = cast(object, json.loads(text))
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    state = cast(dict[str, object], value)
    queue = state.get("queue")
    if not isinstance(queue, list):
        queue = []
    pairs = [
        cast(list[str], pair)
        for pair in cast(list[object], queue)
        if isinstance(pair, list)
        and len(cast(list[object], pair)) == 2
        and all(isinstance(part, str) for part in cast(list[object], pair))
    ]
    exploration = state.get("exploration")
    delay = state.get("delay")
    return {
        "drawn": cast(Drawn, state["drawn"]) if isinstance(state.get("drawn"), dict) else None,
        "drill": cast(ShellDrill, state["drill"]) if isinstance(state.get("drill"), dict) else None,
        "results": results(state.get("results")),
        "exploration": exploration if isinstance(exploration, str) else None,
        "queue": pairs,
        "delay": float(delay)
        if isinstance(delay, (int, float)) and not isinstance(delay, bool) and 0 <= delay <= 5
        else None,
    }


def drawn_line(state: ShellState, lines: Sequence[OpeningLine]) -> tuple[OpeningLine, Side] | None:
    """The catalog line the shell drew, if it still matches this release's catalog."""
    drawn = state["drawn"]
    if not drawn:
        return None
    side = drawn.get("side")
    line = next((row for row in lines if row["id"] == drawn.get("lineId")), None)
    if side not in SIDES or not line or line["moves"] != drawn.get("moves"):
        return None
    return line, side


def adopt(state: ShellState, line: OpeningLine, side: Side) -> Drill | None:
    """Rebuild the shell's drill so Python continues exactly where the player is."""
    if not state["drill"]:
        return None
    # Typed for readability, but it came from the page: check every field.
    shell = cast(dict[str, object], state["drill"])
    ply, hints, mistakes, wrong = (
        count(shell.get("ply")),
        count(shell.get("hints")),
        count(shell.get("mistakes")),
        count(shell.get("moveMistakes")),
    )
    if ply is None or hints is None or mistakes is None or wrong is None:
        return None
    if ply > len(line["moves"]):
        return None
    message = shell.get("message")
    selected = shell.get("selected")
    drill = Drill(
        line,
        side,
        ply=ply,
        hints=hints,
        mistakes=mistakes,
        move_mistakes=wrong,
        hint=shell.get("hint") is True,
        message=message if isinstance(message, str) and len(message) <= 200 else "Your move.",
        introducing=shell.get("introducing") is True,
    )
    board = drill.board
    if isinstance(selected, str) and selected in chess.SQUARE_NAMES:
        piece = board.piece_at(chess.parse_square(selected))
        if drill.own_turn and piece and piece.color == (side == "w"):
            drill.selected = selected
    return drill
