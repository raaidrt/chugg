import chess
import pytest

from chugg.catalog import items, openings
from chugg.feed import main_line, opening_item, start_turn, validate_item
from chugg.models import FeedItem, Side
from chugg.trainer import Drill, check_move, notation, player_move_count, position_at
from chugg.views import trainer

ITALIAN = ["e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5"]


def test_positions_and_verdicts_do_not_mutate_board() -> None:
    board = position_at(ITALIAN, 3)
    assert [move.uci() for move in board.move_stack] == ITALIAN[:3]
    board = chess.Board()
    for source, destination, expected in [
        ("e2", "e4", "correct"),
        ("d2", "d4", "different"),
        ("e2", "e5", "illegal"),
        ("e7", "e5", "illegal"),
    ]:
        assert check_move(board, source, destination, ITALIAN[0]) == expected
    assert board.fen() == chess.Board().fen()
    assert not board.move_stack


def test_castling_capture_en_passant_and_checks() -> None:
    board = position_at(ITALIAN, 6)
    assert check_move(board, "e1", "g1", "e1g1") == "correct"
    board = position_at([*ITALIAN, "e1g1"], 7)
    assert board.piece_at(chess.G1) == chess.Piece(chess.KING, chess.WHITE)
    assert board.piece_at(chess.F1) == chess.Piece(chess.ROOK, chess.WHITE)
    assert board.piece_at(chess.H1) is None
    assert notation([*ITALIAN, "e1g1"]) == "1. e4 e5 2. Nf3 Nc6 3. Bc4 Bc5 4. O-O"
    assert notation(["e2e4", "d7d5", "e4d5", "d8d5"]) == "1. e4 d5 2. exd5 Qxd5"
    board = position_at(["e2e4", "a7a6", "e4e5", "d7d5", "e5d6"], 5)
    assert board.piece_at(chess.D6) == chess.Piece(chess.PAWN, chess.WHITE)
    assert board.piece_at(chess.D5) is None
    assert (
        notation(["e2e4", "e7e5", "f1c4", "d7d6", "d1h5", "g8f6", "h5f7"])
        == "1. e4 e5 2. Bc4 d6 3. Qh5 Nf6 4. Qxf7#"
    )
    assert notation([]) == ""


def test_exact_promotion_required() -> None:
    board = chess.Board("7k/P7/8/8/8/8/8/7K w - - 0 1")
    assert check_move(board, "a7", "a8", "a7a8n", "n") == "correct"
    assert check_move(board, "a7", "a8", "a7a8n", "q") == "different"
    assert check_move(board, "a7", "a8", "a7a8n") == "illegal"


@pytest.mark.parametrize("side", ["w", "b"])
def test_all_drills_complete_for_both_sides(side: Side) -> None:
    for line in items:
        drill = Drill(line, side)
        assert not drill.own_turn
        drill.select("e2")
        assert drill.selected is None
        drill.introducing = False
        while not drill.done:
            if drill.own_turn:
                uci = line["solution"][drill.ply][0]
                drill.select(uci[:2])
                assert uci[2:4] in drill.destinations
                drill.select(uci[2:4])
                if drill.promotion:
                    drill.attempt(*drill.promotion, uci[4:])
            else:
                drill.reply()
        assert drill.mistakes == drill.hints == 0
        assert drill.user_moves(drill.ply) == drill.user_moves()
        assert drill.user_moves() == player_move_count(main_line(line), side)


def test_move_covers_drag_and_drop_paths() -> None:
    drill = Drill(items[1], "w", introducing=False)
    drill.move("e2", "e2")
    drill.move("zz", "e4")
    drill.move("e7", "e5")
    assert drill.selected is None and drill.mistakes == 0
    drill.move("e2", "e5")
    assert drill.mistakes == drill.move_mistakes == 1
    assert drill.message == "Wrong line: that move is illegal."
    drill.move("e2", "d2")
    assert drill.selected == "d2" and drill.mistakes == 1
    drill.move("d2", "d4")
    assert drill.mistakes == drill.move_mistakes == 2
    assert drill.hints == 1 and drill.hint
    assert drill.message == "Wrong line: play e4."
    drill.move("e2", "e4")
    assert drill.ply == 1 and drill.move_mistakes == 0
    assert not drill.hint and drill.message == "Correct."


def test_move_opens_promotion_picker() -> None:
    line = opening_item(
        {
            "id": "test-promotion",
            "familyId": "test",
            "family": "Test",
            "name": "Test promotion",
            "eco": "A00",
            "moves": ["a2a4", "b7b5", "a4b5", "a7a6", "b5a6", "c8b7", "a6b7", "g7g6", "b7a8q"],
            "popularity": 1.0,
            "description": "",
        }
    )
    drill = Drill(line, "w", introducing=False)
    for uci in main_line(line):
        if drill.own_turn:
            drill.move(uci[:2], uci[2:4])
            if drill.promotion:
                assert drill.promotion == ("b7", "a8")
                drill.attempt(*drill.promotion, uci[4:])
        else:
            drill.reply()
    assert drill.done and drill.mistakes == 0


def test_hints_errors_selection_and_odd_endings() -> None:
    drill = Drill(items[1], "w", introducing=False)
    drill.select("e4")
    assert drill.message == "Pick one of your pieces first."
    drill.select("e2")
    drill.select("e2")
    assert drill.selected is None
    drill.select("e2")
    drill.select("e5")
    assert drill.mistakes == 1 and drill.message == "Wrong line: that move is illegal."
    drill.select("d2")
    drill.select("d4")
    assert drill.mistakes == 2 and drill.message == "Wrong line: play e4."
    drill.show_hint()
    drill.show_hint()
    assert drill.hints == 1 and drill.hint
    drill.select("e2")
    drill.select("e4")
    assert drill.ply == 1 and not drill.hint and not drill.own_turn
    drill.show_hint()
    assert drill.hints == 1
    assert player_move_count([*ITALIAN, "e1g1"], "w") == 4
    assert player_move_count([*ITALIAN, "e1g1"], "b") == 3
    assert player_move_count(ITALIAN, "b", 1) == 0
    assert player_move_count(ITALIAN, "w", 5) == 3


def test_wrong_guess_count_resets_for_the_next_player_move() -> None:
    drill = Drill(items[1], "w", introducing=False)
    drill.move("d2", "d4")
    assert drill.move_mistakes == 1 and not drill.hint
    drill.move("e2", "e4")
    drill.reply()
    drill.move("d2", "d4")
    assert drill.move_mistakes == 1 and not drill.hint
    assert drill.hints == 0


def test_wrong_feedback_and_automatic_hint_render_above_the_board() -> None:
    drill = Drill(items[1], "w", introducing=False)
    drill.move("d2", "d4")
    first = trainer(drill)
    assert "Wrong line. Try again." in first
    assert "wrong-flash-odd" in first
    assert first.index("board-feedback") < first.index("chessboard")

    drill.move("g1", "f3")
    second = trainer(drill)
    assert "Wrong line: play e4." in second
    assert "wrong-flash-even" in second
    assert second.count(" hinted") == 2


def puzzle(fen: str, setup: list[str], solution: list[list[str]], side: Side) -> FeedItem:
    return {
        "id": "test-puzzle",
        "kind": "puzzle",
        "fen": fen,
        "side": side,
        "setup": setup,
        "solution": solution,
        "title": "Test puzzle",
        "tags": [],
        "weight": 1.0,
        "meta": {},
    }


def play_through(drill: Drill) -> None:
    drill.introducing = False
    while not drill.done:
        if drill.own_turn:
            uci = drill.expected[0]
            drill.move(uci[:2], uci[2:4])
            if drill.promotion:
                drill.attempt(*drill.promotion, uci[4:])
        else:
            drill.reply()


def test_openings_load_as_feed_items_with_stable_ids() -> None:
    assert [item["id"] for item in items] == [line["id"] for line in openings]
    for item, line in zip(items, openings, strict=True):
        assert item["kind"] == "opening" and item["side"] is None and item["setup"] == []
        assert item["fen"] == chess.STARTING_FEN
        assert main_line(item) == line["moves"]
        assert item["title"] == line["name"] and item["weight"] == line["popularity"]
        assert line["familyId"] in item["tags"] and item["meta"]["eco"] == line["eco"]
        validate_item(item)


# After 1. e4 e5, White to move: White's setup move is played before Black (the user) acts.
OPEN_GAME = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq e6 0 2"
OPEN_GAME_SOLUTION = [["b8c6"], ["f1c4"], ["g7g6", "d8e7"]]


@pytest.mark.parametrize(
    ("fen", "setup", "solution", "side"),
    [
        # White to move from the FEN, no setup: the user (White) moves first.
        ("7k/P7/8/8/8/8/8/7K w - - 0 1", [], [["a7a8q", "a7a8r"]], "w"),
        # Black to move from the FEN, no setup: the user (Black) moves first.
        ("4k3/8/8/8/8/8/5q2/K7 b - - 0 40", [], [["f2b2"]], "b"),
        # White's setup move is auto-played, then Black (the user) answers, and so on.
        (OPEN_GAME, ["d1h5"], OPEN_GAME_SOLUTION, "b"),
        # Black's setup move, then White to move; the opponent replies in between.
        (
            "r1bqkbnr/pppp1ppp/2n5/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR b KQkq - 3 3",
            ["g8f6"],
            [["h5f7"]],
            "w",
        ),
    ],
)
def test_drill_from_any_position_with_either_side_to_move(
    fen: str, setup: list[str], solution: list[list[str]], side: Side
) -> None:
    item = puzzle(fen, setup, solution, side)
    validate_item(item)
    assert start_turn(item) == side
    drill = Drill(item, side, introducing=False)
    assert drill.moves == setup and drill.ply == 0
    assert drill.last_move == (setup[-1] if setup else "")
    assert drill.own_turn and drill.first_turn == side
    play_through(drill)
    assert drill.done and drill.mistakes == 0
    assert drill.moves == [*setup, *main_line(item)]
    assert drill.user_moves(drill.ply) == drill.user_moves() == (len(solution) + 1) // 2


def test_any_accepted_move_counts_and_black_first_notation() -> None:
    item = puzzle("7k/P7/8/8/8/8/8/7K w - - 0 1", [], [["a7a8q", "a7a8r"]], "w")
    drill = Drill(item, "w", introducing=False)
    drill.attempt("a7", "a8", "r")
    assert drill.done and drill.mistakes == 0 and drill.moves == ["a7a8r"]
    assert notation(["f2b2"], "4k3/8/8/8/8/8/5q2/K7 b - - 0 40") == "40... Qb2+"
    assert notation(["d1h5", "b8c6"], OPEN_GAME) == "2. Qh5 Nc6"


def test_invalid_items_are_rejected() -> None:
    with pytest.raises(ValueError, match="Invalid starting position"):
        validate_item(puzzle("8/8/8/8/8/8/8/8 w - - 0 1", [], [["a1a2"]], "w"))
    with pytest.raises(ValueError, match="Illegal move"):
        validate_item(puzzle(chess.STARTING_FEN, ["e2e5"], [["e7e5"]], "b"))
    with pytest.raises(ValueError, match="Illegal move"):
        validate_item(puzzle(chess.STARTING_FEN, [], [["e2e4", "zz"]], "w"))
    with pytest.raises(ValueError, match="accepts no move"):
        validate_item(puzzle(chess.STARTING_FEN, [], [[]], "w"))
    with pytest.raises(ValueError, match="Empty solution"):
        validate_item(puzzle(chess.STARTING_FEN, [], [], "w"))


def test_board_is_cached_and_updated_by_push_and_pop(monkeypatch: pytest.MonkeyPatch) -> None:
    drill = Drill(items[1], "w", introducing=False)
    board = drill.board
    assert drill.board is board

    # Any replay would have to build a fresh board; fail loudly if one is made.
    def no_replay(*_: object, **__: object) -> None:
        raise AssertionError("The drill replayed its line.")

    monkeypatch.setattr(chess.Board, "__init__", no_replay)
    monkeypatch.setattr(chess.Board, "reset", no_replay)
    play = main_line(items[1])
    drill.move(play[0][:2], play[0][2:4])
    drill.reply()
    for _ in range(64):
        assert drill.board is board
        _ = (drill.own_turn, drill.destinations, drill.ply, drill.done, drill.hint_san)
    trainer(drill)
    assert [move.uci() for move in board.move_stack] == play[:2]
    drill.take_back()
    assert drill.board is board and drill.ply == 1 and drill.moves == play[:1]
    monkeypatch.undo()
    # Take-backs never undo the setup moves.
    item = puzzle(OPEN_GAME, ["d1h5"], OPEN_GAME_SOLUTION, "b")
    setup_drill = Drill(item, "b", introducing=False)
    setup_drill.take_back()
    assert setup_drill.moves == ["d1h5"] and setup_drill.own_turn


# Two mates in one: Qd8# (the drilled move) and Ra8#.
TWO_MATES = "6k1/5ppp/8/8/8/8/5PPP/R2Q2K1 w - - 0 1"


def test_mate_in_one_puzzle_accepts_any_mating_move() -> None:
    item = puzzle(TWO_MATES, [], [["d1d8"]], "w")
    validate_item(item)
    for source, destination in [("d1", "d8"), ("a1", "a8")]:
        drill = Drill(item, "w", introducing=False)
        drill.move(source, destination)
        assert drill.done and drill.board.is_checkmate()
        assert drill.verdict == "correct" and drill.message == "Correct."
        assert drill.mistakes == drill.hints == 0
    drill = Drill(item, "w", introducing=False)
    drill.move("d1", "d7")
    assert drill.verdict == "wrong" and drill.mistakes == 1 and drill.ply == 0
    assert "is-wrong" in trainer(drill)
    # Only puzzles widen acceptance to any mate; an opening keeps to its line.
    opening: FeedItem = {**item, "kind": "opening"}
    drill = Drill(opening, "w", introducing=False)
    drill.move("a1", "a8")
    assert drill.verdict == "wrong" and drill.mistakes == 1


def test_two_accepted_moves_at_one_ply_both_count_without_a_mistake() -> None:
    # Puzzle: both listed moves are correct and played.
    solution = [["e2e4", "d2d4"], ["e7e5"], ["g1f3"]]
    for first in ["e2e4", "d2d4"]:
        drill = Drill(puzzle(chess.STARTING_FEN, [], solution, "w"), "w", introducing=False)
        drill.move(first[:2], first[2:4])
        assert drill.verdict == "correct" and drill.moves == [first]
        play_through(drill)
        assert drill.done and drill.mistakes == drill.hints == 0
        assert drill.moves == [first, "e7e5", "g1f3"]

    # Opening: the line is one move order, so the alternative is acknowledged, unpunished.
    line = opening_item(
        {
            "id": "test-alternative",
            "familyId": "test",
            "family": "Test",
            "name": "Test alternative",
            "eco": "C50",
            "moves": ITALIAN,
            "popularity": 1.0,
            "description": "",
        }
    )
    line["solution"][0] = ["e2e4", "d2d4"]
    validate_item(line)
    drill = Drill(line, "w", introducing=False)
    drill.move("d2", "d4")
    assert drill.verdict == "alternative" and drill.ply == 0 and drill.own_turn
    assert drill.message == "Good move, but this line plays e4."
    assert drill.mistakes == drill.move_mistakes == drill.hints == 0 and not drill.hint
    view = trainer(drill)
    assert "is-alternative" in view and "is-wrong" not in view and "wrong-flash" not in view
    assert view.count(" hinted") == 2
    drill.move("e2", "e4")
    assert drill.verdict == "correct" and drill.ply == 1
    play_through(drill)
    assert drill.done and drill.mistakes == drill.hints == 0 and drill.moves == ITALIAN


def test_three_verdicts_and_alternatives_that_would_break_the_line() -> None:
    # After 1. g4 f5, the line's 2. Qh5 is blocked, so g4 cannot be played in its place.
    item = puzzle(chess.STARTING_FEN, [], [["e2e4", "g2g4"], ["f7f5"], ["d1h5"]], "w")
    validate_item(item)
    drill = Drill(item, "w", introducing=False)
    drill.move("a2", "a3")
    assert drill.verdict == "wrong" and drill.mistakes == drill.move_mistakes == 1
    drill.move("g2", "g4")
    assert drill.verdict == "alternative" and drill.message == "Good move, but this line plays e4."
    assert drill.mistakes == drill.move_mistakes == 1 and drill.ply == 0
    assert "is-wrong" not in trainer(drill)
    drill.move("e2", "e4")
    assert drill.verdict == "correct" and drill.move_mistakes == 0
    drill.reply()
    assert drill.verdict is None
    drill.take_back()
    assert drill.verdict is None and drill.ply == 1
