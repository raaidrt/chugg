"""Golden contracts captured from the pre-migration TypeScript/chess.js implementation."""

import json
from pathlib import Path
from typing import TypedDict, cast

import pytest

from chugg.catalog import catalog, items_by_id, openings
from chugg.catalog_build import Reference, Selection, generate
from chugg.models import Side
from chugg.trainer import Drill, notation, position_at

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).parents[1]


class Position(TypedDict):
    fen: str
    san: str
    legal: list[str]


class LinePositions(TypedDict):
    id: str
    plies: list[Position]


POSITIONS = cast(list[LinePositions], json.loads((FIXTURES / "legacy-positions.json").read_text()))


@pytest.mark.parametrize("reference", POSITIONS, ids=[row["id"] for row in POSITIONS])
def test_every_position_notation_and_legal_move_matches_chess_js(reference: LinePositions) -> None:
    line = next(row for row in openings if row["id"] == reference["id"])
    for ply, expected in enumerate(reference["plies"]):
        board = position_at(line["moves"], ply)
        assert board.fen() == expected["fen"]
        assert notation(line["moves"][:ply]) == expected["san"]
        assert sorted(move.uci() for move in board.legal_moves) == expected["legal"]


@pytest.mark.parametrize("side", ["w", "b"])
@pytest.mark.parametrize("reference", POSITIONS, ids=[row["id"] for row in POSITIONS])
def test_feed_item_drills_walk_the_golden_positions(reference: LinePositions, side: Side) -> None:
    # The same fixtures, read through the opening's feed item and the drill's cached board.
    drill = Drill(items_by_id[reference["id"]], side, introducing=False)
    for ply, expected in enumerate(reference["plies"]):
        assert drill.ply == ply
        assert drill.board.fen() == expected["fen"]
        assert notation(drill.moves) == expected["san"]
        assert sorted(move.uci() for move in drill.board.legal_moves) == expected["legal"]
        if drill.done:
            break
        if drill.own_turn:
            uci = drill.expected[0]
            drill.attempt(uci[:2], uci[2:4], uci[4:])
        else:
            drill.reply()
    assert drill.done and drill.mistakes == 0 and drill.ply == len(reference["plies"]) - 1


def test_catalog_regeneration_preserves_every_field_and_version() -> None:
    selection = cast(
        list[Selection], json.loads((ROOT / "scripts/catalog-selection.json").read_text())
    )
    reference = cast(Reference, json.loads((ROOT / "scripts/catalog-counts.json").read_text()))
    assert generate(selection, reference) == catalog
    assert catalog["metadata"]["version"] == "1-b8f3863f076d"
    assert len(openings) == len({row["id"] for row in openings}) == 45
    assert len({row["familyId"] for row in openings}) == 13
    assert sum(row["popularity"] for row in openings) == reference["classifiedGames"] == 8910
    assert (
        reference["classifiedGames"] + reference["unclassifiedGames"] + reference["skippedGames"]
        == reference["totalGames"]
        == 34669
    )
    assert sum(file["games"] for file in reference["files"]) == reference["totalGames"]
