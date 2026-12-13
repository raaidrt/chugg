"""Feed items: the generic drill content the trainer and sampler work with."""

import chess

from chugg.models import FeedItem, OpeningLine, Side


def opening_item(line: OpeningLine) -> FeedItem:
    """An opening line as a feed item; its ID stays the line ID, so progress still matches."""
    return {
        "id": line["id"],
        "kind": "opening",
        "fen": chess.STARTING_FEN,
        "side": None,
        "setup": [],
        "solution": [[uci] for uci in line["moves"]],
        "title": line["name"],
        "tags": [line["familyId"], line["eco"]],
        "weight": line["popularity"],
        "meta": {
            "eco": line["eco"],
            "familyId": line["familyId"],
            "family": line["family"],
            "description": line["description"],
        },
    }


def main_line(item: FeedItem) -> list[str]:
    """The solution's first choice at every ply: the line the drill plays through."""
    return [moves[0] for moves in item["solution"]]


def start_turn(item: FeedItem) -> Side:
    """The side to move once the setup moves have been played."""
    turn = chess.Board(item["fen"]).turn
    return "w" if turn == (len(item["setup"]) % 2 == 0) else "b"


def validate_item(item: FeedItem) -> None:
    """Raise ValueError unless the FEN is valid and every setup and solution move is legal."""
    board = chess.Board(item["fen"])
    if not board.is_valid():
        raise ValueError(f"Invalid starting position for {item['id']}.")
    for uci in item["setup"]:
        board.push(_legal(board, uci, item["id"]))
    if not item["solution"]:
        raise ValueError(f"Empty solution for {item['id']}.")
    for moves in item["solution"]:
        if not moves:
            raise ValueError(f"A solution ply of {item['id']} accepts no move.")
        for uci in moves:
            _legal(board, uci, item["id"])
        board.push_uci(moves[0])


def _legal(board: chess.Board, uci: str, item_id: str) -> chess.Move:
    try:
        move = chess.Move.from_uci(uci)
    except ValueError:
        move = None
    if move is None or move not in board.legal_moves:
        raise ValueError(f"Illegal move {uci} in {item_id}.")
    return move
