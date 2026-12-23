"""Cost model and expected-cost decisions (PRD §9.2).

Defaults are assumptions to sensitivity-test, not industry truth.
Decisions are amount-aware by construction: at $500 review wins
from ~1% fraud probability, at $10 approve wins until ~33%.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

APPROVE, REVIEW, BLOCK = "APPROVE", "REVIEW", "BLOCK"
DECISIONS = (APPROVE, REVIEW, BLOCK)


@dataclass(frozen=True)
class CostParams:
    chargeback_fee: float = 15.0
    recovery_rate: float = 0.20
    review_cost: float = 5.0
    review_residual_fraud: float = 0.10
    block_legit_base: float = 25.0
    block_legit_pct: float = 0.02

    def to_dict(self) -> dict[str, float]:
        return asdict(self)


@dataclass(frozen=True)
class Multipliers:
    review: float = 1.0
    block: float = 1.0


def expected_costs(
    p: np.ndarray, amount: np.ndarray, params: CostParams, mult: Multipliers
) -> dict[str, np.ndarray]:
    p = np.asarray(p, dtype=float)
    amount = np.asarray(amount, dtype=float)
    fraud_loss = (1 - params.recovery_rate) * amount + params.chargeback_fee
    return {
        APPROVE: p * fraud_loss,
        REVIEW: params.review_cost * mult.review
        + p * params.review_residual_fraud * fraud_loss,
        BLOCK: (1 - p) * (params.block_legit_base + params.block_legit_pct * amount) * mult.block,
    }


def decide(
    p: np.ndarray, amount: np.ndarray, params: CostParams, mult: Multipliers
) -> np.ndarray:
    costs = expected_costs(p, amount, params, mult)
    stacked = np.column_stack([costs[d] for d in DECISIONS])
    return np.array(DECISIONS, dtype=object)[np.argmin(stacked, axis=1)]


def realized_cost(
    decisions: np.ndarray, y: np.ndarray, amount: np.ndarray, params: CostParams
) -> np.ndarray:
    """Per-transaction realized cost under the accounting in design.md."""
    decisions = np.asarray(decisions, dtype=object)
    y = np.asarray(y, dtype=float)
    amount = np.asarray(amount, dtype=float)
    fraud_loss = (1 - params.recovery_rate) * amount + params.chargeback_fee
    cost = np.zeros(len(y))
    approve = decisions == APPROVE
    review = decisions == REVIEW
    block = decisions == BLOCK
    cost[approve] = y[approve] * fraud_loss[approve]
    cost[review] = (
        params.review_cost
        + y[review] * params.review_residual_fraud * fraud_loss[review]
    )
    cost[block] = (1 - y[block]) * (
        params.block_legit_base + params.block_legit_pct * amount[block]
    )
    return cost


def decision_rates(decisions: np.ndarray) -> dict[str, float]:
    decisions = np.asarray(decisions, dtype=object)
    return {d: float((decisions == d).mean()) if len(decisions) else 0.0 for d in DECISIONS}
