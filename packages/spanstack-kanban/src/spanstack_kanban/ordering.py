"""Fractional indexing: float positions so drag-order inserts touch one row.

New items start ``STEP`` apart. Inserting between two neighbours takes the
midpoint, so repeated inserts halve the gap. When the gap falls below
``MIN_GAP`` (or the midpoint is no longer strictly between the neighbours in
float arithmetic) precision is exhausted: ``position_between`` returns
``None`` and the caller rebalances the whole list back to ``STEP`` spacing,
preserving order, then retries.
"""

from __future__ import annotations

import math

STEP = 1024.0
MIN_GAP = 1e-9


def position_between(before: float | None, after: float | None) -> float | None:
    """Position strictly between ``before`` and ``after`` (either may be None).

    Returns ``None`` when precision is exhausted and the caller must
    rebalance before retrying.
    """
    for value in (before, after):
        if value is not None and (isinstance(value, bool) or not math.isfinite(value)):
            raise ValueError(f"position must be a finite number, got {value!r}")
    if before is None and after is None:
        return STEP
    if after is None:
        return before + STEP  # type: ignore[operator]
    if before is None:
        return after - STEP
    if after <= before:
        raise ValueError(f"positions out of order: {before!r} !< {after!r}")
    if after - before < MIN_GAP:
        return None
    midpoint = before + (after - before) / 2.0
    if not before < midpoint < after:  # float rounding swallowed the gap
        return None
    return midpoint


def rebalanced_positions(count: int) -> list[float]:
    """Even ``STEP``-spaced positions for ``count`` items, order preserved."""
    if count < 0:
        raise ValueError(f"count must be >= 0, got {count}")
    return [STEP * (i + 1) for i in range(count)]
