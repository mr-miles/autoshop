"""Prediction rules, version 1 (docs/4-technical-design.md). Pure functions, no I/O."""

from dataclasses import dataclass
from datetime import timedelta

RULE_VERSION = "1"


@dataclass
class Frequency:
    days_per_unit: float
    confidence: str  # high | medium | low
    spread: float
    gaps: int


def _weighted_median(pairs):
    """pairs: (value, weight). First value where running weight reaches half the total."""
    pairs = sorted(pairs)
    half = sum(w for _, w in pairs) / 2
    run = 0.0
    for v, w in pairs:
        run += w
        if run >= half:
            return v


def combine_same_day(purchases):
    """purchases: iterable of (date, amount). Sums amounts bought on the same day."""
    by_day = {}
    for d, a in purchases:
        by_day[d] = by_day.get(d, 0) + a
    return sorted(by_day.items())


def calculate(purchases, today):
    """Return Frequency or None if fewer than two purchases (no gaps).

    Caller removes one-off orders, missing lines and purchases before history_from.
    """
    pts = combine_same_day(purchases)
    gaps = []  # (days_per_unit, weight)
    for (d0, a0), (d1, _) in zip(pts, pts[1:], strict=False):
        if a0 <= 0:
            continue
        dpu = (d1 - d0).days / a0
        weight = 0.5 ** (max((today - d1).days, 0) / 365)
        gaps.append((dpu, weight))
    if not gaps:
        return None
    chosen = _weighted_median(gaps)
    # Spread: (weighted) median distance of the gaps from the chosen figure, over the figure.
    # The design's raisins example (0.54) only works out with the weighted median.
    spread = _weighted_median([(abs(v - chosen), w) for v, w in gaps]) / chosen
    n = len(gaps)
    if n >= 5 and spread <= 0.25:
        conf = "high"
    elif n >= 3 and spread <= 0.60:
        conf = "medium"
    else:
        conf = "low"
    return Frequency(chosen, conf, spread, n)


def next_due(last_date, last_amount, days_per_unit):
    return last_date + timedelta(days=round(last_amount * days_per_unit))


def typical_amount(last_three_amounts):
    """Median of the last three amounts bought, in base units: what is usually needed."""
    a = sorted(last_three_amounts[-3:])
    return a[len(a) // 2] if len(a) % 2 else (a[len(a) // 2 - 1] + a[len(a) // 2]) / 2


def suggested_quantity(last_three_amounts, pack_size):
    """The typical amount as whole packs (at least 1), a first guess."""
    med = typical_amount(last_three_amounts)
    if not pack_size:
        return max(1, round(med))
    return max(1, round(med / pack_size))


def next_order(order_dates, today, lookahead_days=None):
    """PRED-12. order_dates: dates of the shop's regular (non one-off) orders.

    Returns (date, due_now). The date is the last order plus the shop's look-ahead, or plus
    the median gap between the last six orders. With no history: today + 7 days.
    """
    dates = sorted(set(order_dates))
    if not dates:
        return today + timedelta(days=7), False
    last = dates[-1]
    if lookahead_days:
        gap = lookahead_days
    elif len(dates) >= 2:
        recent = dates[-6:]
        gaps = sorted((b - a).days for a, b in zip(recent, recent[1:], strict=False))
        n = len(gaps)
        gap = gaps[n // 2] if n % 2 else (gaps[n // 2 - 1] + gaps[n // 2]) / 2
    else:
        gap = 7
    due = last + timedelta(days=round(gap))
    return due, today > due
