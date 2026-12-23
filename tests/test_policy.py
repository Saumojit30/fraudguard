import numpy as np
import pytest

from fraudguard.evaluation.metrics import cluster_bootstrap
from fraudguard.policy.costs import (
    APPROVE,
    BLOCK,
    REVIEW,
    CostParams,
    Multipliers,
    decide,
    decision_rates,
    expected_costs,
    realized_cost,
)
from fraudguard.policy.derive import derive_multipliers
from fraudguard.policy.reasons import reason_codes

PARAMS = CostParams()


def test_break_even_amount_dependence():
    # p=5%: $500 must not approve, $10 approves (design.md scenario).
    decisions = decide(np.array([0.05, 0.05]), np.array([500.0, 10.0]),
                       PARAMS, Multipliers())
    assert decisions[0] in (REVIEW, BLOCK)
    assert decisions[1] == APPROVE


def test_expected_cost_hand_computed():
    costs = expected_costs(np.array([0.1]), np.array([100.0]), PARAMS, Multipliers())
    fraud_loss = 0.8 * 100 + 15  # 95
    assert costs[APPROVE][0] == pytest.approx(0.1 * fraud_loss)
    assert costs[REVIEW][0] == pytest.approx(5 + 0.1 * 0.1 * fraud_loss)
    assert costs[BLOCK][0] == pytest.approx(0.9 * (25 + 2))


def test_multiplier_monotonicity():
    rng = np.random.default_rng(42)
    p = rng.beta(0.5, 20, size=5000)
    amount = rng.lognormal(4, 1, size=5000)
    rates_low = decision_rates(decide(p, amount, PARAMS, Multipliers(review=1)))
    rates_high = decision_rates(decide(p, amount, PARAMS, Multipliers(review=50)))
    assert rates_high[REVIEW] <= rates_low[REVIEW]


def test_cap_derivation_holds_caps():
    rng = np.random.default_rng(7)
    # Many mid-probability rows: unconstrained policy reviews far >2%.
    p = rng.beta(2, 5, size=20_000)
    amount = rng.lognormal(5, 1, size=20_000)
    mult, rates = derive_multipliers(p, amount, PARAMS)
    assert rates[REVIEW] <= 0.02
    assert rates[BLOCK] <= 0.005
    assert mult.review >= 1 and mult.block >= 1


def test_realized_cost_identities():
    y = np.array([1, 0, 1, 0])
    amount = np.array([100.0, 100.0, 200.0, 50.0])
    approve_all = np.full(4, APPROVE, dtype=object)
    costs = realized_cost(approve_all, y, amount, PARAMS)
    assert costs.sum() == pytest.approx((0.8 * 100 + 15) + (0.8 * 200 + 15))
    block_all = np.full(4, BLOCK, dtype=object)
    costs = realized_cost(block_all, y, amount, PARAMS)
    assert costs.sum() == pytest.approx((25 + 2) + (25 + 1))


def test_reason_codes_deterministic_and_capped():
    features = {
        "amount_ratio_to_prior_median": 6.4,
        "geo_velocity_kmh": 900.0,
        "velocity_count_1h": 5,
        "velocity_sum_24h": 5000.0,
        "is_night": 1,
        "channel": "online",
        "merchant_novelty": 1,
        "category_novelty": 1,
        "is_first_transaction": 0,
    }
    codes = reason_codes(features, amount=800.0)
    assert codes == reason_codes(features, amount=800.0)
    assert len(codes) == 3
    assert codes[0] == "AMOUNT_6X_CARD_MEDIAN"
    quiet = {"amount_ratio_to_prior_median": 1.0, "velocity_count_1h": 0,
             "velocity_sum_24h": 50.0, "is_night": 0, "channel": "pos",
             "merchant_novelty": 0, "category_novelty": 0,
             "is_first_transaction": 0, "geo_velocity_kmh": 10.0}
    assert reason_codes(quiet, amount=40.0) == []


def test_cluster_bootstrap_ci_contains_estimate():
    rng = np.random.default_rng(42)
    n_cards, per_card = 200, 20
    cards = np.repeat([f"ct_{i}" for i in range(n_cards)], per_card)
    y = (rng.random(n_cards * per_card) < 0.05).astype(int)
    p = np.clip(y * 0.7 + rng.random(len(y)) * 0.3, 0, 1)
    cost_policy = np.where(y == 1, 10.0, 1.0)
    cost_baseline = np.where(y == 1, 100.0, 0.0)
    result = cluster_bootstrap(cards, y, p, cost_policy, cost_baseline,
                               n_resamples=200)
    savings = result["savings_per_10k"]
    assert savings["ci_lo"] <= savings["mean"] <= savings["ci_hi"]
    assert savings["ci_lo"] > 0  # policy clearly cheaper by construction
    assert result["n_cards"] == n_cards
