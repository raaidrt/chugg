"""Escaped HTML presentation; existing class names and assets preserve the visual design."""

import json
from collections.abc import Callable, Sequence
from html import escape
from pathlib import Path
from typing import cast

import chess

from chugg.catalog import families, openings
from chugg.models import LineProgress, SideFilter
from chugg.sampling import EXPLORATION_MAX, EXPLORATION_MIN
from chugg.trainer import Drill, notation
from chugg.ui_types import ButtonAction

ICONS = cast(dict[str, str], json.loads((Path(__file__).parent / "data/icons.json").read_text()))
# Inline markup paints in the same frame as the surrounding DOM; <img> pieces decoded
# asynchronously and blinked on every full re-render.
PIECES = cast(dict[str, str], json.loads((Path(__file__).parent / "data/pieces.json").read_text()))
e = escape


def icon(name: str, size: int = 18) -> str:
    return (
        ICONS[name]
        .replace('width="24"', f'width="{size}"')
        .replace('height="24"', f'height="{size}"')
    )


def button(
    content: str,
    action: ButtonAction,
    css: str = "",
    *,
    value: str = "",
    label: str = "",
    disabled: bool = False,
    extra: str = "",
) -> str:
    attributes = [
        'type="button"',
        f'class="{e(css)}"',
        f'data-action="{e(action)}"',
        f'data-value="{e(value)}"',
    ]
    if label:
        attributes.append(f'aria-label="{e(label)}"')
    if disabled:
        attributes.append("disabled")
    if extra:
        attributes.append(extra)
    return f"<button {' '.join(attributes)}>{content}</button>"


SIDE_OPTIONS: tuple[tuple[SideFilter, str], ...] = (
    ("any", "Both sides"),
    ("w", "White only"),
    ("b", "Black only"),
)


def options(choices: Sequence[tuple[str, str]], selected: str) -> str:
    return "".join(
        f'<option value="{e(key)}"{" selected" if key == selected else ""}>{e(name)}</option>'
        for key, name in choices
    )


def home(
    ready: bool,
    exploration: float,
    *,
    family_id: str,
    side: SideFilter,
    remaining: int,
    total: int,
    can_reset: bool,
) -> str:
    percent = round((exploration - EXPLORATION_MIN) / (EXPLORATION_MAX - EXPLORATION_MIN) * 100)
    # Each opening is a separate drill from each side, and is counted that way.
    filtered = family_id != "all" or side != "any"
    status = (
        "Every drill in this feed has had its turn. Reset or change the filters to see more."
        if not remaining and filtered
        else "Every opening has had its turn from both sides. Reset to see them again."
        if not remaining
        else f"All {total} drills can still come up."
        if remaining == total
        else f"{remaining} of {total} drills left to come up."
    )
    start = button(
        "Start", "start", "primary-button start-button", disabled=not ready or not remaining
    )
    reset = button(
        icon("RotateCcw", 15) + " Reset history",
        "reset-history",
        "text-button reset-button",
        disabled=not ready or not can_reset,
    )
    disabled = "disabled" if not ready else ""
    family_options = options([("all", "All openings"), *families], family_id)
    side_options = options(SIDE_OPTIONS, side)
    return f"""
        <main class="home-page">
            {button(icon("Menu", 22), "menu", "icon-button home-menu", label="Open menu")}
            <div class="home-hero">
                <h1 class="home-title">Chugg</h1>
                {start}
                <div class="feed-filters">
                    <select data-action="feed-family" aria-label="Openings for new drills" {disabled}>
                        {family_options}
                    </select>
                    <select data-action="feed-side" aria-label="Side for new drills" {disabled}>
                        {side_options}
                    </select>
                </div>
                <div class="variety-control">
                    <input
                        type="range"
                        data-action="exploration"
                        min="{EXPLORATION_MIN}"
                        max="{EXPLORATION_MAX}"
                        step="0.05"
                        value="{exploration:g}"
                        aria-label="Opening variety"
                        aria-valuetext="{percent}% random"
                        {disabled}
                    />
                    <div class="variety-labels" aria-hidden="true">
                        <span>Popular</span>
                        <span>Random</span>
                    </div>
                </div>
                <div class="history-control">
                    <p class="history-status" aria-live="polite">{status}</p>
                    {reset}
                </div>
            </div>
        </main>
    """


def header() -> str:
    return f"""
        <header class="site-header">
            <div class="header-inner">
                {button("Chugg", "practice", "brand", label="Chugg home")}
                {button(icon("Menu", 20), "menu", "icon-button", label="Open menu")}
            </div>
        </header>
    """


def library(query: str, family: str, progress: list[LineProgress]) -> str:
    family_options = options([("", "All families"), *families], family)
    cards: list[str] = []
    for row in openings:
        if (
            family and row["familyId"] != family
        ) or query.lower() not in f"{row['name']} {row['family']} {row['eco']}".lower():
            continue
        learned = any(item["lineId"] == row["id"] for item in progress)
        status = (
            f'<span class="practiced-label">{icon("Check", 13)} Practiced</span>'
            if learned
            else f'<span class="small-muted">{e(row["family"])}</span>'
        )
        cards.append(
            button(
                f"""
                    <div class="library-card-top">
                        <span class="eco-tag">{row["eco"]}</span>
                        {status}
                    </div>
                    <h2>{e(row["name"])}</h2>
                    <div class="library-card-bottom">
                        <span>Practice opening</span>
                        {icon("ArrowRight")}
                    </div>
                """,
                "start",
                "library-card",
                value=row["id"],
            )
        )
    empty = ""
    if not cards:
        empty = f"""
            <div class="empty-state">
                {icon("Search", 28)}
                <h2>No matching openings</h2>
                <p>Try another name or choose a different family.</p>
                {button("Clear filters", "clear-filters", "secondary-button")}
            </div>
        """
    return f"""
        <main class="collection-page page-enter">
            <div class="page-heading">
                <div>
                    <h1>Openings</h1>
                </div>
                <span class="count-pill">{len(openings)} variations</span>
            </div>
            <div class="library-tools">
                <label class="search-field">
                    {icon("Search")}
                    <input
                        data-action="search"
                        value="{e(query)}"
                        placeholder="Search opening, variation, or ECO…"
                        aria-label="Search openings"
                    />
                </label>
                <select data-action="family" aria-label="Filter opening family">
                    {family_options}
                </select>
            </div>
            <div class="library-grid">
                {"".join(cards)}
            </div>
            {empty}
        </main>
    """


def progress_page(records: list[LineProgress], date: Callable[[int], str]) -> str:
    total = sum(row["completions"] for row in records)
    clean = sum(row["cleanCompletions"] for row in records)
    unique = len({row["lineId"] for row in records})
    if records:
        rows: list[str] = []
        for row in sorted(records, key=lambda item: -item["lastCompletedAt"]):
            opening = next((item for item in openings if item["id"] == row["lineId"]), None)
            side = "White" if row["side"] == "w" else "Black"
            name = opening["name"] if opening else "Opening from another catalog"
            plural = "completion" if row["completions"] == 1 else "completions"
            rows.append(
                button(
                    f"""
                        {PIECES[row["side"] + "N"]}
                        <div>
                            <h3>{e(name)}</h3>
                            <p>{side} · {row["completions"]} {plural} · {row["cleanCompletions"]} clean</p>
                        </div>
                        <span class="progress-date">{e(date(row["lastCompletedAt"]))}</span>
                        {icon("ChevronRight")}
                    """,
                    "start",
                    "progress-row",
                    value=row["lineId"],
                    disabled=opening is None,
                )
            )
        content = f"""
            <section class="recent-practice">
                <div class="section-heading">
                    <h2>Your practiced lines</h2>
                    <span class="small-muted">White and Black tracked separately</span>
                </div>
                {"".join(rows)}
            </section>
        """
    else:
        content = f"""
            <div class="empty-state">
                <div class="empty-piece">
                    {PIECES["wN"]}
                </div>
                <h2>No completed openings yet</h2>
                <p>Complete an opening to start seeing your progress here.</p>
                {button("Practice " + icon("ArrowRight"), "practice", "primary-button")}
            </div>
        """
    return f"""
        <main class="collection-page progress-page page-enter">
            <div class="page-heading">
                <div>
                    <h1>Your progress</h1>
                </div>
            </div>
            <div class="stat-grid">
                <div>
                    <span>Practice sessions</span>
                    <strong>{total}</strong>
                </div>
                <div>
                    <span>Variations explored</span>
                    <strong>{unique}<small> / {len(openings)}</small></strong>
                </div>
                <div>
                    <span>Clean recalls</span>
                    <strong>{clean}</strong>
                    <p>Completed without hints or retries</p>
                </div>
            </div>
            {content}
            <p class="local-data-note">
                {icon("ShieldCheck", 16)} Your progress stays on this device.
                {button("Manage backups", "settings", "text-button")}
            </p>
        </main>
    """


def chessboard(drill: Drill) -> str:
    files = "abcdefgh" if drill.side == "w" else "hgfedcba"
    ranks = range(8, 0, -1) if drill.side == "w" else range(1, 9)
    board = drill.board
    destinations = drill.destinations
    last = drill.last_move
    # A hint, or an alternative's "this line plays X", marks the line's move.
    shown = drill.hint or drill.verdict == "alternative"
    hint = drill.expected[0] if shown and drill.expected else ""
    interactive = drill.own_turn and not drill.promotion
    squares: list[str] = []
    for ri, rank in enumerate(ranks):
        for fi, file in enumerate(files):
            square = f"{file}{rank}"
            piece = board.piece_at(chess.parse_square(square))
            classes = ["square", "dark" if (ord(file) - 97 + rank) % 2 == 0 else "light"]
            if square == drill.selected:
                classes.append("selected")
            if square in (last[:2], last[2:4]):
                classes.append("last-move")
            if square in (hint[:2], hint[2:4]):
                classes.append("hinted")
            content = ""
            name = "empty"
            if piece:
                color = "w" if piece.color else "b"
                content = PIECES[color + piece.symbol().upper()]
                name = f"{'White' if piece.color else 'Black'} {chess.piece_name(piece.piece_type)}"
            if square in destinations:
                content += f'<span class="destination{" capture" if piece else ""}"></span>'
            if fi == 0:
                content += f'<span class="rank-label" aria-hidden="true">{rank}</span>'
            if ri == 7:
                content += f'<span class="file-label" aria-hidden="true">{file}</span>'
            markers = f'data-testid="square-{square}" aria-pressed="{str(square == drill.selected).lower()}"'
            if interactive and piece and piece.color == (drill.side == "w"):
                markers += ' data-draggable="true"'
            squares.append(
                button(
                    content,
                    "square",
                    " ".join(classes),
                    value=square,
                    label=f"{square}, {name}",
                    disabled=not interactive,
                    extra=markers,
                )
            )
    side = "White" if drill.side == "w" else "Black"
    return f"""
        <div
            class="chessboard{" interactive" if interactive else ""}"
            role="group"
            aria-label="Chessboard, {side} at the bottom. Select a piece, then its destination."
        >
            {"".join(squares)}
        </div>
    """


def trainer(drill: Drill) -> str:
    item = drill.item
    if drill.introducing:
        return f"""
            <main class="opening-intro" aria-live="polite">
                <h1 class="opening-intro-title">{e(item["title"])}</h1>
            </main>
        """
    eco = f'<span class="eco-tag">{e(item["meta"]["eco"])}</span>' if "eco" in item["meta"] else ""
    completed = drill.user_moves(drill.ply)
    total = drill.user_moves()
    message = (
        "Line complete." if drill.done else drill.message if drill.own_turn else "Chugg is moving…"
    )
    feedback_classes = ["feedback", "board-feedback"]
    if drill.hint:
        feedback_classes.append("is-hint")
    if drill.verdict == "wrong":
        feedback_classes.append("is-wrong")
    elif drill.verdict == "alternative":
        feedback_classes.append("is-alternative")
    board_classes = ["board-wrap"]
    if drill.verdict == "wrong":
        board_classes.append("wrong-flash-odd" if drill.mistakes % 2 else "wrong-flash-even")
    promotion = ""
    if drill.promotion:
        options = "".join(
            button(
                PIECES[drill.side + piece.upper()],
                "promote",
                value=piece,
                label=f"Promote to {name}",
            )
            for piece, name in [("q", "queen"), ("r", "rook"), ("b", "bishop"), ("n", "knight")]
        )
        promotion = f"""
            <div class="promotion-overlay">
                <div
                    class="promotion-card"
                    role="dialog"
                    aria-modal="true"
                    aria-labelledby="promotion-heading"
                >
                    <h3 id="promotion-heading">Promote to</h3>
                    <div class="promotion-options">
                        {options}
                    </div>
                    {button("Cancel", "cancel-promotion", "text-button")}
                </div>
            </div>
        """
    if drill.done:
        retries = "retry" if drill.mistakes == 1 else "retries"
        hints = "hint" if drill.hints == 1 else "hints"
        actions = f"""
            <div class="completion-actions">
                <span class="completion-summary">
                    Done · {drill.mistakes} {retries} · {drill.hints} {hints}
                </span>
                {button(icon("RotateCcw", 16), "replay", "secondary-button", label="Play again")}
                {button("Next " + icon("ArrowRight"), "start", "primary-button next-opening-button")}
            </div>
        """
    else:
        hint_button = button(
            icon("Lightbulb", 17) + " Hint",
            "hint",
            "secondary-button hint-button",
            disabled=not drill.own_turn or drill.hint,
        )
        actions = f"""
            <div class="drill-actions">
                {hint_button}
            </div>
        """
    return f"""
        <main class="trainer-page" data-complete="{str(drill.done).lower()}">
            <header class="training-heading">
                {button(icon("X", 20), "practice", "icon-button trainer-exit", label="Back to home")}
                <div class="training-heading-text">
                    <h1 class="training-title" tabindex="-1">{e(item["title"])}</h1>
                    <div class="training-meta">
                        {eco}
                        <span>{"White" if drill.side == "w" else "Black"}</span>
                        <span class="training-count">{completed}/{total}</span>
                    </div>
                </div>
                {button(icon("List", 20), "moves", "icon-button trainer-moves", label="View moves")}
            </header>
            <section class="training-board-section">
                <div class="board-stage">
                    <div class="{" ".join(feedback_classes)}" aria-live="polite">
                        <p>{e(message)}</p>
                    </div>
                    <div class="{" ".join(board_classes)}">
                        {chessboard(drill)}
                        {promotion}
                    </div>
                </div>
            </section>
            <section class="training-details" aria-label="Drill controls">
                <div class="progress-track" aria-hidden="true">
                    <span style="width:{completed / total * 100 if total else 0}%"></span>
                </div>
                {actions}
            </section>
        </main>
    """


def moves_dialog(drill: Drill) -> str:
    moves = notation(drill.moves, drill.item["fen"]) if drill.moves else "No moves yet."
    return f'<p class="move-notation">{e(moves)}</p>'
