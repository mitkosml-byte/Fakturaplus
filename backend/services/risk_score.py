"""The financial picture's risk score: how likely it is that the books hold a
mistake or an inconsistency that in time could lead to an inspection, a
penalty or an accounting problem. Never a finding of a breach - a warning
light, as in a car: it comes on when a figure leaves the business's own
normal, and says to look at it in time.

Each indicator gives a score of 0-100; the score gives one of five levels:
0 normal risk, 1 heightened attention, 2 a review recommended, 3 high risk
of an accounting mistake, 4 a critical deviation - a check with the
accountant recommended now. The picture's score is the worst indicator's,
raised a little by the others that also call for a review - never by more
than a few points, so several warnings together tip a picture over at most
one level.

A figure is judged against the business's own history, not against a
fixed percentage: its median over the past year and how far it usually
strays (the median absolute deviation, robust to a single odd month), and
how long the deviation lasts - one odd month is a hint, three are a
pattern."""
from statistics import median
from typing import Iterable, List, Optional, Sequence

# Where each level starts, on the 0-100 score.
LEVEL_FLOORS = (0, 20, 40, 60, 80)
# Strays up to this many usual spreads are the business's own normal.
QUIET_Z = 1.5
# This many spreads and more is as far as a score goes.
LOUD_Z = 6.0
# The least spread a history is taken to have - a perfectly steady past
# would turn every small move into a huge one.
MIN_RELATIVE_SPREAD = 0.10
# A history needs this many periods before the business's normal is known.
MIN_HISTORY = 4
# The others' share added to the worst indicator's score - only of those
# that call for a review themselves, and at most MAX_RAISE points.
OTHERS_WEIGHT = 0.15
OTHERS_FROM = 40.0
MAX_RAISE = 9.0
# One deviating period of the last three counts for this much of its score.
SINGLE_PERIOD_WEIGHT = 0.6


def level_of(score: float) -> int:
    level = 0
    for index, floor in enumerate(LEVEL_FLOORS):
        if score >= floor:
            level = index
    return level


def clamp(score: float) -> float:
    return max(0.0, min(100.0, score))


def baseline(history: Sequence[float], min_spread: float = 0.0) -> Optional[dict]:
    """The business's normal for a figure: its median and its usual spread
    (1.4826 x the median absolute deviation - a standard deviation for a
    normal spread, unmoved by one odd period). None while the history is
    too short to tell."""
    values = [value for value in history if value is not None]
    if len(values) < MIN_HISTORY:
        return None
    middle = median(values)
    spread = 1.4826 * median(abs(value - middle) for value in values)
    spread = max(spread, abs(middle) * MIN_RELATIVE_SPREAD, min_spread)
    return {"median": middle, "spread": spread, "periods": len(values)}


def deviation(value: float, normal: dict) -> float:
    """How many usual spreads a value is from the normal - signed."""
    return (value - normal["median"]) / normal["spread"] if normal["spread"] > 0 else 0.0


def deviation_score(z: float) -> float:
    """0 within the business's own normal, rising to 100 far beyond it."""
    return clamp((abs(z) - QUIET_Z) / (LOUD_Z - QUIET_Z) * 100)


def lasting(scores: Sequence[float]) -> float:
    """How much a recent deviation counts by how long it lasts: the last
    three periods' scores - the worst counts in full when another period
    strays about as far (at least half as much), for less when it stands
    alone. A steady deviation, however small, is a pattern; one odd month a
    hint."""
    worst = max(scores, default=0.0)
    if worst <= 0:
        return 0.0
    alike = sum(1 for score in scores if score >= worst * 0.5)
    return clamp(worst * (1.0 if alike >= 2 else SINGLE_PERIOD_WEIGHT))


def combine(scores: Iterable[float]) -> float:
    """The picture's score: the worst indicator's, raised a little by the
    others that call for a review too - several of them together are worth
    more of a look, though never a different picture."""
    ordered: List[float] = sorted((clamp(score) for score in scores), reverse=True)
    if not ordered:
        return 0.0
    others = sum(score for score in ordered[1:] if score >= OTHERS_FROM)
    return clamp(ordered[0] + min(MAX_RAISE, OTHERS_WEIGHT * others))
