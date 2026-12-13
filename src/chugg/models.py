"""Typed domain objects; camel-case keys deliberately preserve the version 1 wire format."""

from typing import Literal, TypedDict

Side = Literal["w", "b"]


class OpeningLine(TypedDict):
    id: str
    familyId: str
    family: str
    name: str
    eco: str
    moves: list[str]
    popularity: float
    description: str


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
    # The spaced-repetition schedule (database and backup version 2): a Leitner box and
    # when the drill is next due, in milliseconds since the epoch.
    box: int
    dueAt: int


class Preferences(TypedDict):
    """Reserved for backup compatibility; the app does not read these yet.

    Every backup version requires this object, so it is still validated, stored,
    exported, and merged on import. Sampling uses every family, and the side is random.
    """

    side: Side
    familyId: str


class Backup(TypedDict):
    app: Literal["chugg"]
    # Version 1 backups predate the schedule; parsing upgrades them, so this is always 2.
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
