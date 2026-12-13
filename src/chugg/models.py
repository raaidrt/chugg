"""Typed domain objects; camel-case keys deliberately preserve the backup wire format."""

from typing import Literal, TypedDict

Side = Literal["w", "b"]
# The side a new drill may be drawn for: one side only, or either at random.
SideFilter = Literal["w", "b", "any"]


class OpeningLine(TypedDict):
    id: str
    familyId: str
    family: str
    name: str
    eco: str
    moves: list[str]
    popularity: float
    description: str


# The kinds of content the feed can serve; openings are the only kind the catalog ships.
FeedKind = Literal["opening", "puzzle"]


class FeedItem(TypedDict):
    """One drill the feed can serve, whatever its content kind.

    The board starts at ``fen``; ``setup`` is auto-played before anyone is asked to move;
    then ``solution`` lists every remaining ply in order, the user's and the opponent's
    alternating. At the user's plies the first listed move is the drilled one and the
    others are accepted without a mistake (see ``trainer.judge``); at the opponent's the
    first is played. A puzzle also accepts any checkmate where the drilled move mates. ``side`` is fixed when the content has one (puzzles), or ``None``
    when the sampler chooses it (openings). ``id`` is the stable key progress and the
    sampling history use; for openings it is the catalog line ID.
    """

    id: str
    kind: FeedKind
    fen: str
    side: Side | None
    setup: list[str]
    solution: list[list[str]]
    title: str
    # Filterable labels: family ID and ECO code for openings. The first tag is the
    # item's variety group: the feed avoids serving two drills from one group back to back.
    tags: list[str]
    # Sampling weight: an opening's popularity.
    weight: float
    # Kind-specific display fields: eco, familyId, family, description for openings.
    meta: dict[str, str]


class DrillResult(TypedDict):
    lineId: str
    side: Side
    mistakes: int
    hints: int
    completedAt: int


class LineProgress(TypedDict):
    lineId: str
    side: Side
    completions: int
    cleanCompletions: int
    lastCompletedAt: int
    lastMistakes: int
    lastHints: int
    # Spaced-repetition schedule (see ``schedule``): the Leitner box and when the drill is
    # next due, in epoch milliseconds. Records from before scheduling derive both.
    box: int
    dueAt: int


class Preferences(TypedDict):
    # Feed filters for sampled drills; "all" and "any" leave the feed unrestricted.
    side: SideFilter
    familyId: str


class Backup(TypedDict):
    app: Literal["chugg"]
    # Version 2 adds the schedule to every record; version 1 backups are upgraded on import.
    version: Literal[2]
    exportedAt: int
    preferences: Preferences
    progress: list[LineProgress]


class CatalogMetadata(TypedDict):
    version: str
    date: str
    source: str
    description: str
    sourceCommit: str
    sourceUrl: str
    popularityMethod: str
    totalGames: int
    classifiedGames: int
    unclassifiedGames: int
    skippedGames: int
    lineCount: int
    familyCount: int


class Catalog(TypedDict):
    metadata: CatalogMetadata
    openings: list[OpeningLine]
