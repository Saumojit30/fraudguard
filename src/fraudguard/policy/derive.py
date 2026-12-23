"""Capacity-cap multiplier derivation on the Policy split (PRD §9.3)."""

from __future__ import annotations

import numpy as np

from fraudguard.policy.costs import (
    BLOCK,
    REVIEW,
    CostParams,
    Multipliers,
    decide,
    decision_rates,
)

REVIEW_CAP = 0.02
BLOCK_CAP = 0.005
_GRID = np.concatenate([[1.0], np.logspace(0, 3, 121)[1:]])


def _smallest_multiplier(
    p: np.ndarray,
    amount: np.ndarray,
    params: CostParams,
    base: Multipliers,
    action: str,
    cap: float,
) -> float:
    floor = base.review if action == REVIEW else base.block
    for value in _GRID[floor <= _GRID]:
        mult = (
            Multipliers(review=float(value), block=base.block)
            if action == REVIEW
            else Multipliers(review=base.review, block=float(value))
        )
        rates = decision_rates(decide(p, amount, params, mult))
        if rates[action] <= cap:
            return float(value)
    return float(_GRID[-1])


def derive_multipliers(
    p: np.ndarray,
    amount: np.ndarray,
    params: CostParams,
    review_cap: float = REVIEW_CAP,
    block_cap: float = BLOCK_CAP,
) -> tuple[Multipliers, dict[str, float]]:
    """Smallest multipliers making caps hold on the given (Policy) rows.

    Review first, then block (raising review cost pushes rows toward
    block), iterated twice. Returns multipliers + resulting rates.
    """
    mult = Multipliers()
    # Multipliers only increase; raising one can push rows into the
    # other capped action, so iterate until both caps hold together.
    for _ in range(20):
        review = _smallest_multiplier(p, amount, params, mult, REVIEW, review_cap)
        mult = Multipliers(review=review, block=mult.block)
        block = _smallest_multiplier(p, amount, params, mult, BLOCK, block_cap)
        mult = Multipliers(review=mult.review, block=block)
        rates = decision_rates(decide(p, amount, params, mult))
        if rates[REVIEW] <= review_cap and rates[BLOCK] <= block_cap:
            break
    rates = decision_rates(decide(p, amount, params, mult))
    return mult, rates
