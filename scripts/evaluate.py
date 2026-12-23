"""Derive cost policy on Policy split; single frozen test evaluation.

Usage: .venv/bin/python scripts/evaluate.py [--bundle artifacts/candidate-...]

Writes artifacts/policy.json, artifacts/evaluation_report.json/.md.
Test is touched once here with everything frozen (Change 4 design).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fraudguard.evaluation.metrics import (
    alert_metrics,
    cluster_bootstrap,
    money_table,
    operating_points,
    slices,
)
from fraudguard.features.definitions import compute_features
from fraudguard.features.history import HistoryRecord, summarize_records
from fraudguard.features.online import request_from_row
from fraudguard.models.artifacts import load_bundle
from fraudguard.models.calibration import expected_calibration_error
from fraudguard.models.candidates import RulesBaseline
from fraudguard.models.metrics import ranking_metrics
from fraudguard.policy.costs import (
    APPROVE,
    BLOCK,
    REVIEW,
    CostParams,
    decide,
    decision_rates,
    realized_cost,
)
from fraudguard.policy.derive import derive_multipliers


def load_split(data_dir: Path, split: str) -> pd.DataFrame:
    feats = pd.read_parquet(
        data_dir / "features.parquet", filters=[("split", "==", split)]
    )
    canonical = pd.read_parquet(data_dir / "transactions.parquet")[
        ["transaction_id", "card_token", "amount"]
    ]
    return feats.merge(canonical, on="transaction_id", how="left", validate="one_to_one")


def score(model, calibrator, df: pd.DataFrame) -> np.ndarray:
    raw = model.predict_score(df)
    return np.asarray(calibrator.predict(raw), dtype=float)


def rules_decisions(rules: RulesBaseline, df: pd.DataFrame) -> np.ndarray:
    s = rules.score(df)
    return np.where(s >= 4, BLOCK, np.where(s >= 2, REVIEW, APPROVE)).astype(object)


def cold_start(
    model, calibrator, params, mult, data_dir: Path, test: pd.DataFrame
) -> dict[str, object]:
    rng = np.random.default_rng(42)
    fraud_idx = test.index[test["is_fraud"] == 1].to_numpy()
    legit_idx = test.index[test["is_fraud"] == 0].to_numpy()
    sample_idx = np.concatenate(
        [rng.choice(fraud_idx, size=min(2000, len(fraud_idx)), replace=False),
         rng.choice(legit_idx, size=18000, replace=False)]
    )
    sample = test.loc[sample_idx].reset_index(drop=True)
    canonical = pd.read_parquet(data_dir / "transactions.parquet")
    canonical = canonical[canonical["card_token"].isin(set(sample["card_token"]))]
    by_card = {
        card: group.sort_values(["timestamp", "transaction_id"])
        for card, group in canonical.groupby("card_token")
    }
    canonical_by_id = canonical.set_index("transaction_id")

    results: dict[str, object] = {"sample_rows": int(len(sample))}
    y = sample["is_fraud"].to_numpy()
    amount = sample["amount"].to_numpy(dtype=float)
    full_p = score(model, calibrator, sample)
    full_decisions = decide(full_p, amount, params, mult)
    results["full_history"] = {
        "pr_auc": ranking_metrics(y, full_p)["pr_auc"],
        "cost_per_10k": float(realized_cost(full_decisions, y, amount, params).mean() * 1e4),
    }
    for n in (0, 5, 20):
        feature_rows = []
        for _, row in sample.iterrows():
            canon_row = canonical_by_id.loc[row["transaction_id"]]
            request = request_from_row(
                pd.Series({**canon_row.to_dict(), "transaction_id": row["transaction_id"]})
            )
            history = by_card[row["card_token"]]
            prior = history[history["timestamp"] < request.timestamp].head(n)
            records = [
                HistoryRecord(
                    transaction_id=str(r.transaction_id), card_token=str(r.card_token),
                    timestamp=pd.Timestamp(r.timestamp), amount=float(r.amount),
                    merchant_id=str(r.merchant_id),
                    merchant_category=str(r.merchant_category),
                    merch_lat=float(r.merch_lat), merch_long=float(r.merch_long),
                )
                for r in prior.itertuples()
            ]
            feature_rows.append(compute_features(request, records, summarize_records(records)))
        truncated = pd.DataFrame(feature_rows)
        for col in ("merchant_category", "channel"):
            truncated[col] = truncated[col].astype(str)
        p = score(model, calibrator, truncated)
        decisions = decide(p, amount, params, mult)
        results[f"first_{n}_prior"] = {
            "pr_auc": ranking_metrics(y, p)["pr_auc"],
            "cost_per_10k": float(realized_cost(decisions, y, amount, params).mean() * 1e4),
            "decision_rates": decision_rates(decisions),
        }
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="data/processed")
    parser.add_argument("--artifacts-dir", default="artifacts")
    parser.add_argument("--bundle", default=None)
    args = parser.parse_args()
    data_dir, artifacts = Path(args.data_dir), Path(args.artifacts_dir)
    bundle_dir = Path(args.bundle) if args.bundle else sorted(artifacts.glob("candidate-*"))[-1]
    model, calibrator, metadata = load_bundle(bundle_dir)
    print(f"Bundle: {bundle_dir} (run {metadata['run_id']})")

    params = CostParams()
    policy_df = load_split(data_dir, "policy")
    p_policy = score(model, calibrator, policy_df)
    mult, policy_rates = derive_multipliers(
        p_policy, policy_df["amount"].to_numpy(dtype=float), params
    )
    print(f"Multipliers review={mult.review:.3f} block={mult.block:.3f}; "
          f"Policy rates {policy_rates}")
    manifest = json.loads((data_dir / "split_manifest.json").read_text())
    git_sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                             text=True, check=False).stdout.strip() or "unknown"
    policy_doc = {
        "policy_version": "pol-1",
        "cost_params": params.to_dict(),
        "multipliers": {"review": mult.review, "block": mult.block},
        "caps": {"review": 0.02, "block": 0.005},
        "policy_split_rates": policy_rates,
        "bundle_run_id": metadata["run_id"],
        "dataset_hash": manifest["dataset_hash"],
        "git_sha": git_sha,
        "created_at": datetime.now(UTC).isoformat(),
    }
    (artifacts / "policy.json").write_text(json.dumps(policy_doc, indent=2) + "\n")

    # ---- single frozen test evaluation ----
    test = load_split(data_dir, "test")
    y = test["is_fraud"].to_numpy()
    amount = test["amount"].to_numpy(dtype=float)
    p = score(model, calibrator, test)
    policy_decisions = decide(p, amount, params, mult)

    rules_cfg = json.loads((artifacts / "runs" / "rules.json").read_text())["config"]
    rules = RulesBaseline(
        amount_ratio_threshold=rules_cfg["amount_ratio_threshold"],
        log_amount_threshold=rules_cfg["log_amount_threshold"],
        weights=rules_cfg["weights"],
    )
    strategies = {
        "approve_all": np.full(len(test), APPROVE, dtype=object),
        "rules": rules_decisions(rules, test),
        "ml_threshold_0.50": np.where(p >= 0.5, BLOCK, APPROVE).astype(object),
        "ml_cost_policy": policy_decisions,
    }
    money = money_table(strategies, y, amount, params)
    baselines = {k: v["cost_per_10k"] for k, v in money.items() if k != "ml_cost_policy"}
    best_baseline = min(baselines, key=lambda k: baselines[k])
    savings = baselines[best_baseline] - money["ml_cost_policy"]["cost_per_10k"]

    bootstrap = cluster_bootstrap(
        test["card_token"].to_numpy(), y, p,
        realized_cost(policy_decisions, y, amount, params),
        realized_cost(strategies[best_baseline], y, amount, params),
    )
    ece, bins = expected_calibration_error(y, p)
    from sklearn.metrics import brier_score_loss

    sensitivity = []
    for review_cost in (2.0, 5.0, 20.0):
        for block_base in (10.0, 25.0, 50.0):
            scenario = replace(params, review_cost=review_cost, block_legit_base=block_base)
            s_mult, _ = derive_multipliers(
                p_policy, policy_df["amount"].to_numpy(dtype=float), scenario
            )
            s_decisions = decide(p, amount, scenario, s_mult)
            sensitivity.append({
                "review_cost": review_cost, "block_legit_base": block_base,
                "multipliers": {"review": s_mult.review, "block": s_mult.block},
                "test_rates": decision_rates(s_decisions),
                "cost_per_10k": float(
                    realized_cost(s_decisions, y, amount, scenario).mean() * 1e4
                ),
                "approve_all_cost_per_10k": float(
                    realized_cost(strategies["approve_all"], y, amount, scenario).mean() * 1e4
                ),
            })

    prevalence_sensitivity = []
    base_prev = float(y.mean())
    for target in (0.001, 0.005, 0.02):
        w = np.where(y == 1, target / base_prev, (1 - target) / (1 - base_prev))
        alerted = policy_decisions != APPROVE
        prevalence_sensitivity.append({
            "prevalence": target,
            "precision_at_alert": float(np.sum(w[alerted] * y[alerted]) / np.sum(w[alerted])),
            "alerts_per_10k": float(np.sum(w[alerted]) / np.sum(w) * 1e4),
            "cost_per_10k": float(
                np.sum(w * realized_cost(policy_decisions, y, amount, params))
                / np.sum(w) * 1e4
            ),
        })

    report = {
        "bundle_run_id": metadata["run_id"],
        "policy": policy_doc,
        "test_rows": int(len(test)),
        "test_fraud": int(y.sum()),
        "ranking": operating_points(y, p),
        "alert": alert_metrics(y, policy_decisions),
        "calibration": {
            "brier": float(brier_score_loss(y, p)),
            "ece": ece,
            "gate_ece_max": 0.02,
            "gate_pass": bool(ece <= 0.02),
            "reliability_bins": bins,
        },
        "money_per_10k": money,
        "best_baseline": best_baseline,
        "savings_per_10k_vs_best_baseline": savings,
        "bootstrap": bootstrap,
        "sensitivity_cost_grid": sensitivity,
        "sensitivity_prevalence": prevalence_sensitivity,
        "slices": slices(test, y, policy_decisions),
        "cold_start": cold_start(model, calibrator, params, mult, data_dir, test),
        "caveats": [
            "On-Sparkov results; simulator separability inflates performance.",
            "Counterfactual history: blocked fraud would not generate later velocity.",
            "Cost parameters are assumptions; see sensitivity grid.",
        ],
    }
    (artifacts / "evaluation_report.json").write_text(
        json.dumps(report, indent=2, default=str) + "\n"
    )

    md = [
        "# FraudGuard evaluation report (frozen test, Change 4)",
        "",
        f"Bundle `{metadata['run_id']}`, policy `pol-1`, test {len(test)} rows, "
        f"{int(y.sum())} fraud ({base_prev:.3%}).",
        "",
        "## Ranking and calibration",
        f"- PR-AUC {report['ranking']['pr_auc']:.4f} "
        f"(baseline prevalence {base_prev:.4f}), ROC-AUC {report['ranking']['roc_auc']:.4f}",
        f"- Recall @ FPR 0.1%/0.5%/1%: "
        f"{report['ranking']['recall_at_fpr_0.001']:.4f} / "
        f"{report['ranking']['recall_at_fpr_0.005']:.4f} / "
        f"{report['ranking']['recall_at_fpr_0.01']:.4f}",
        f"- Brier {report['calibration']['brier']:.6f}, ECE {ece:.6f}, "
        f"gate (<=0.02): {'PASS' if ece <= 0.02 else 'FAIL'}",
        f"- Policy rates on test: {decision_rates(policy_decisions)}",
        "",
        "## Money (cost per 10k transactions, assumed costs)",
    ]
    for name, values in money.items():
        md.append(f"- {name}: ${values['cost_per_10k']:,.2f}")
    ci = bootstrap["savings_per_10k"]
    md += [
        f"- Savings vs best baseline ({best_baseline}): ${savings:,.2f} per 10k, "
        f"95% cluster-bootstrap CI [${ci['ci_lo']:,.2f}, ${ci['ci_hi']:,.2f}]",
        "",
        "## Caveats",
        *[f"- {c}" for c in report["caveats"]],
        "",
        "Full sensitivity, slices, and cold-start tables: evaluation_report.json.",
    ]
    (artifacts / "evaluation_report.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
