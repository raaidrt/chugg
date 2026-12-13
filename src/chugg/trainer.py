"""Chess rules and drill state, independent of DOM, clocks, and storage."""

from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Literal

import chess

from chugg.models import FeedItem, Side


def position_at(moves: list[str], ply: int, fen: str = chess.STARTING_FEN) -> chess.Board:
    board = chess.Board(fen)
    for uci in moves[:ply]:
        board.push_uci(uci)
    return board


def player_move_count(
    moves: list[str], side: Side, ply: int | None = None, first: Side = "w"
) -> int:
    """How many of ``moves[:ply]`` belong to ``side`` when ``first`` moves first."""
    return len(moves[:ply][0 if side == first else 1 :: 2])


def check_move(
    board: chess.Board,
    source: str,
    destination: str,
    expected: str | Collection[str],
    promotion: str = "",
) -> Literal["correct", "different", "illegal"]:
    """Judge a move against the accepted move (or moves) without touching the board."""
    accepted = {expected} if isinstance(expected, str) else set(expected)
    try:
        move = chess.Move.from_uci(source + destination + promotion)
        if move not in board.legal_moves:
            return "illegal"
        return "correct" if move.uci() in accepted else "different"
    except ValueError:
        return "illegal"


def notation(moves: list[str], fen: str = chess.STARTING_FEN) -> str:
    """SAN with move numbers, from any position; a Black first move reads "1... e5"."""
    board = chess.Board(fen)
    result: list[str] = []
    for index, uci in enumerate(moves):
        move = board.parse_uci(uci)
        if board.turn == chess.WHITE:
            prefix = f"{board.fullmove_number}. "
        else:
            prefix = f"{board.fullmove_number}... " if index == 0 else ""
        result.append(prefix + board.san(move))
        board.push(move)
    return " ".join(result)


@dataclass
class Drill:
    """A feed item being played: setup auto-played, then the user and Chugg alternate.

    The current position is cached on ``board`` and moves are pushed (or popped by
    ``take_back``) as the drill advances, so reading it never replays the line.
    """

    item: FeedItem
    side: Side
    selected: str | None = None
    hints: int = 0
    mistakes: int = 0
    move_mistakes: int = 0
    hint: bool = False
    message: str = "Your move."
    promotion: tuple[str, str] | None = None
    introducing: bool = True
    reported: bool = False
    board: chess.Board = field(init=False, repr=False, compare=False)
    # Who makes the first solution move: the side to move once setup is played.
    first_turn: Side = field(init=False, repr=False, compare=False)
    _setup_plies: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.board = chess.Board(self.item["fen"])
        for uci in self.item["setup"]:
            self.board.push_uci(uci)
        self._setup_plies = len(self.board.move_stack)
        self.first_turn = "w" if self.board.turn == chess.WHITE else "b"

    @property
    def ply(self) -> int:
        """Solution plies played so far; setup moves are not counted."""
        return len(self.board.move_stack) - self._setup_plies

    @property
    def moves(self) -> list[str]:
        """Every move on the board from the starting FEN, setup included."""
        return [move.uci() for move in self.board.move_stack]

    @property
    def last_move(self) -> str:
        return self.board.peek().uci() if self.board.move_stack else ""

    @property
    def expected(self) -> list[str]:
        """The moves accepted at the current ply; empty once the drill is done."""
        return [] if self.done else self.item["solution"][self.ply]

    @property
    def done(self) -> bool:
        return self.ply >= len(self.item["solution"])

    def user_moves(self, ply: int | None = None) -> int:
        """The user's moves among the first ``ply`` solution plies (all of them by default)."""
        return player_move_count(
            [moves[0] for moves in self.item["solution"]], self.side, ply, self.first_turn
        )

    @property
    def own_turn(self) -> bool:
        return not self.introducing and not self.done and self.board.turn == (self.side == "w")

    def take_back(self) -> None:
        """Undo the last solution ply; setup moves stay on the board."""
        if self.ply:
            self.board.pop()
            self.selected = self.promotion = None
            self.move_mistakes = 0
            self.hint = False

    @property
    def destinations(self) -> list[str]:
        return [
            chess.square_name(move.to_square)
            for move in self.board.legal_moves
            if self.selected == chess.square_name(move.from_square)
        ]

    def attempt(self, source: str, destination: str, promotion: str = "") -> None:
        if not self.own_turn:
            return
        verdict = check_move(self.board, source, destination, self.expected, promotion)
        self.promotion = None
        self.selected = None
        if verdict == "correct":
            self.board.push(chess.Move.from_uci(source + destination + promotion))
            self.move_mistakes = 0
            self.hint = False
            self.message = "Correct."
        else:
            self.mistakes += 1
            self.move_mistakes += 1
            if self.move_mistakes >= 2:
                if not self.hint:
                    self.hints += 1
                    self.hint = True
                self.message = f"Wrong line: play {self.hint_san}."
            else:
                self.message = (
                    "Wrong line: that move is illegal."
                    if verdict == "illegal"
                    else "Wrong line. Try again."
                )

    @property
    def hint_san(self) -> str:
        return self.board.san(self.board.parse_uci(self.expected[0]))

    def select(self, square: str) -> None:
        if not self.own_turn or self.promotion:
            return
        piece = self.board.piece_at(chess.parse_square(square))
        if self.selected == square:
            self.selected = None
        elif piece and piece.color == (self.side == "w"):
            self.selected = square
        elif not self.selected:
            self.message = "Pick one of your pieces first."
        else:
            selected_piece = self.board.piece_at(chess.parse_square(self.selected))
            if (
                selected_piece
                and selected_piece.piece_type == chess.PAWN
                and square[1] in "18"
                and square in self.destinations
            ):
                self.promotion = (self.selected, square)
            else:
                self.attempt(self.selected, square)

    def move(self, source: str, destination: str) -> None:
        """Drag-and-drop equivalent of selecting a piece, then its destination."""
        if not self.own_turn or self.promotion or source == destination:
            return
        try:
            piece = self.board.piece_at(chess.parse_square(source))
            landing = chess.parse_square(destination)
        except ValueError:
            return
        if not piece or piece.color != (self.side == "w"):
            return
        self.selected = source
        landed = self.board.piece_at(landing)
        if landed and landed.color == (self.side == "w"):
            self.selected = destination
            return
        if (
            piece.piece_type == chess.PAWN
            and destination[1] in "18"
            and destination in self.destinations
        ):
            self.promotion = (source, destination)
        else:
            self.attempt(source, destination)

    def show_hint(self) -> None:
        if self.own_turn and not self.hint:
            self.hints += 1
            self.hint = True
            self.message = f"Play {self.hint_san}."

    def reply(self) -> None:
        if not self.introducing and not self.done and not self.own_turn:
            self.board.push_uci(self.expected[0])
            self.message = "Your move."
