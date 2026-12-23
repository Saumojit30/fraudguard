"""Promotion gate (PRD §14): the only path from candidate to serving.

Checks, in order: bundle checksum/schema verification (load_bundle
refuses tampered bundles), calibration ECE on the Policy split
<= 0.02 (Policy is held out from calibrator fitting; ECE on
Calibrate would be in-sample and meaningless — measured ~1e-19
on the first real run, which is how this was caught),
expected cost on the Policy split non-inferior to the
champion within 2% with review/block caps holding. Test split is
never touched. The serving pointer is written only on full pass;
the previous pointer is retained for rollback.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from fraudguard.models.artifacts import load_bundle
from fraudguard.models.calibration import expected_calibration_error
from fraudguard.policy.costs import (
    CostParams,
    Multipliers,
    decide,
    decision_rates,
    realized_cost,
)

ECE_GATE = 0.02
NON_INFERIORITY = 1.02


@dataclass
class GateResult:
    passed: bool
    checks: dict[str, Any] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)


def _score(bundle_dir: str, frame: pd.DataFrame) -> np.ndarray:
    model, calibrator, _ = load_bundle(bundle_dir)
    raw = model.predict_score(frame)
    return np.asarray(calibrator.predict(raw), dtype=float)


def evaluate_gate(
    candidate_dir: str,
    policy: dict[str, Any],
    calibrate: pd.DataFrame,
    policy_split: pd.DataFrame,
    champion_dir: str | None = None,
) -> GateResult:
    result = GateResult(passed=True)
    params = CostParams(**policy["cost_params"])
    mult = Multipliers(**policy["multipliers"])
    caps = policy.get("caps", {"review": 0.02, "block": 0.005})

    # 1. Checksums/schema: load_bundle raises on any mismatch.
    try:
        _, _, metadata = load_bundle(candidate_dir)
        result.checks["bundle_run_id"] = metadata.get("run_id")
        result.checks["checksums"] = "verified"
    except Exception as exc:
        result.passed = False
        result.failures.append(f"bundle verification failed: {exc}")
        return result

    # 2. Calibration ECE on Policy split (held out from fitting).
    p_policy_for_ece = _score(candidate_dir, policy_split)
    ece, _ = expected_calibration_error(
        policy_split["is_fraud"].to_numpy(dtype=float), p_policy_for_ece
    )
    result.checks["policy_ece"] = float(ece)
    result.checks["ece_gate"] = ECE_GATE
    if ece > ECE_GATE:
        result.passed = False
        result.failures.append(f"ECE {ece:.4f} > gate {ECE_GATE}")

    # 3. Policy-split cost + caps, non-inferior to champion.
    y = policy_split["is_fraud"].to_numpy(dtype=float)
    amount = (
        policy_split["amount"].to_numpy(dtype=float)
        if "amount" in policy_split
        else np.exp(policy_split["log_amount"].to_numpy(dtype=float))
    )
    p = p_policy_for_ece
    decisions = decide(p, amount, params, mult)
    rates = decision_rates(decisions)
    cost = float(realized_cost(decisions, y, amount, params).mean() * 10_000)
    result.checks["policy_cost_per_10k"] = cost
    result.checks["policy_rates"] = rates
    if rates["REVIEW"] > caps["review"] or rates["BLOCK"] > caps["block"]:
        result.passed = False
        result.failures.append(f"caps violated: {rates} vs {caps}")
    if champion_dir:
        p_champ = _score(champion_dir, policy_split)
        champ_decisions = decide(p_champ, amount, params, mult)
        champ_cost = float(
            realized_cost(champ_decisions, y, amount, params).mean() * 10_000
        )
        result.checks["champion_cost_per_10k"] = champ_cost
        if cost > champ_cost * NON_INFERIORITY:
            result.passed = False
            result.failures.append(
                f"cost {cost:.2f} > champion {champ_cost:.2f} x {NON_INFERIORITY}"
            )
    return result


def promote(
    candidate_dir: str,
    policy_path: str,
    pointer_path: str,
    calibrate: pd.DataFrame,
    policy_split: pd.DataFrame,
    champion_dir: str | None = None,
) -> GateResult:
    policy = json.loads(Path(policy_path).read_text())
    result = evaluate_gate(
        candidate_dir, policy, calibrate, policy_split, champion_dir
    )
    if not result.passed:
        return result  # pointer untouched: no manual bypass
    pointer = Path(pointer_path)
    pointer.parent.mkdir(parents=True, exist_ok=True)
    if pointer.exists():
        shutil.copyfile(pointer, pointer.with_suffix(".prev.json"))
    pointer.write_text(
        json.dumps(
            {
                "bundle_dir": candidate_dir,
                "policy_path": policy_path,
                "promoted_at": datetime.now(UTC).isoformat(),
                "gate": result.checks,
            },
            indent=2,
        )
    )
    return result


def rollback(pointer_path: str) -> dict[str, Any]:
    """Repoint serving to the previous bundle. Returns the pointer."""
    pointer = Path(pointer_path)
    prev = pointer.with_suffix(".prev.json")
    if not prev.exists():
        raise FileNotFoundError(f"no previous pointer at {prev}")
    current = pointer.read_text() if pointer.exists() else None
    restored = prev.read_text()
    pointer.write_text(restored)
    if current is not None:
        prev.write_text(current)  # rollback is itself reversible
    return json.loads(restored)
