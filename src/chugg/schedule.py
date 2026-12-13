"""Leitner-box spaced repetition for feed drills, one schedule per ``[itemId, side]``.

A clean completion moves a drill up one box; any mistake or hint drops it back to box 0.
Each box waits longer before the drill is due again. Box 0 is due at once: the feed's
cooldown is what keeps a missed drill from repeating straight away, so it returns a few
drills later. A skip defers a drill without touching its box, so it never counts as a miss.
"""

MINUTE = 60_000
HOUR = 60 * MINUTE
DAY = 24 * HOUR
# How long each box waits after a completion before the drill is due again.
BOX_INTERVALS: tuple[int, ...] = (
    0,
    10 * MINUTE,
    HOUR,
    DAY,
    3 * DAY,
    7 * DAY,
    21 * DAY,
    60 * DAY,
)
MAX_BOX = len(BOX_INTERVALS) - 1
# A skipped drill waits at least this long before it is due again.
SKIP_DELAY = 10 * MINUTE


def next_box(box: int, mistakes: int, hints: int) -> int:
    """Promote a clean recall one box; demote any mistake or hint to box 0."""
    return min(MAX_BOX, box + 1) if mistakes == 0 and hints == 0 else 0


def due_at(box: int, completed_at: int) -> int:
    return completed_at + BOX_INTERVALS[min(MAX_BOX, max(0, box))]


def legacy_box(mistakes: int, hints: int) -> int:
    """The box for a record that predates scheduling: its last attempt is all we know."""
    return next_box(0, mistakes, hints)


def skipped_due(due: int, now: int) -> int:
    """A skip pushes the due date out, never in."""
    return max(due, now + SKIP_DELAY)
