# Cost policy and evaluation — the money decision, judged once

## Why

PRD §9–§10. Change 3 produced a calibrated probability (LightGBM,
Tune PR-AUC 0.9807, isotonic OOF ECE 0.000165). A probability is not
a decision. This change builds the expected-cost
APPROVE/REVIEW/BLOCK policy — amount-aware, capacity-capped,
derived on the Policy split — and then touches the Test split
**exactly once** with the frozen pipeline to answer, in money:
does this beat approve-all, the rules baseline, and a naive 0.50
threshold, and with what uncertainty?

This is the change the whole split discipline exists for. If the
test verdict is bad, it is reported bad; nothing is retuned on test.

## What Changes

- `src/fraudguard/policy/` — cost model and decision policy:
  - `CostParams` with PRD §9.2 defaults, explicitly labelled
    assumptions: chargeback fee $15, recovery 0.20, review cost
    $5, review residual fraud 0.10, block-legit cost $25 + 2% of
    amount.
  - Expected-cost decision: argmin over APPROVE / REVIEW / BLOCK
    of the PRD §9.2 formulas, given calibrated `p` and amount.
    Break-even behaviour ($10 vs $500) unit-tested with
    hand-computed values.
  - Capacity caps: review rate ≤ 2%, block rate ≤ 0.5%, enforced
    by Lagrange-style multipliers on review cost / block penalty,
    searched on the **Policy split only** and frozen into
    `policy.json` (cost params + multipliers + policy version +
    provenance hashes). If caps cannot hold without destroying
    savings, the tension is reported, not silently relaxed.
  - Reason codes: up to 3 deterministic codes from feature
    deviations (`AMOUNT_6X_CARD_MEDIAN`, `VELOCITY_1H_HIGH`,
    `NEW_MERCHANT_FOR_CARD`, `GEO_VELOCITY_HIGH`,
    `NIGHT_ONLINE_HIGH_AMOUNT`, …) — signals present, honestly
    not model internals (PRD §9.5).
- `src/fraudguard/evaluation/` + `scripts/evaluate.py` — frozen
  test evaluation, run once, writing
  `artifacts/evaluation_report.json` + `.md`:
  - Ranking: PR-AUC with prevalence baseline, ROC-AUC, recall @
    FPR {0.1%, 0.5%, 1%}, precision/recall at policy alert rate,
    approve/review/block rates.
  - Calibration on test: Brier, ECE, reliability bins; PRD §8
    gate verdict (test ECE ≤ 0.02 TARGET) stated pass/fail.
  - Money: realized cost per 10k transactions for approve-all,
    rules baseline (a-priori score→decision mapping, documented),
    ML @ 0.50 threshold, ML + cost policy. Savings claimed only
    vs. the best baseline.
  - Uncertainty: cluster bootstrap by `card_token` (500 resamples)
    for PR-AUC and cost-difference CIs. No CI, no savings claim.
  - Sensitivity (mandatory, PRD §9.4): review cost {$2,$5,$20} ×
    block-legit base {$10,$25,$50} (multipliers re-derived on
    Policy per scenario), prevalence reweighted {0.1%, 0.5%, 2%}
    with precision/review-load impact stated plainly.
  - Slices: amount band, channel, category, night/day, history
    depth (cold vs warm), merchant novelty — decision rates and
    recall per slice, so a sacrificed slice is visible.
  - Cold-start simulation: 20k sampled test rows rescored with
    history truncated to first N ∈ {0, 5, 20} prior transactions
    (online feature path), PR-AUC/cost degradation reported.

## Decisions framed for approval (recommendations are the defaults)

1. **Cost defaults:** accept PRD §9.2 assumptions as-is. They are
   invented; the sensitivity table exists precisely so the
   conclusion does not hinge on them.
2. **Capacity caps:** review ≤ 2%, block ≤ 0.5% on Policy. With
   Tune precision@top-2% at 0.31, the review queue will be mostly
   legit — that is the operational reality the caps encode.
3. **Bootstrap:** 500 cluster resamples by card. Enough for a
   stable CI on cost difference; more is compute theatre.

## Out of scope

- Serving/API/simulator (Changes 5/6), deployment/monitoring
  (Change 7), promotion gate machinery (the gate *verdict* is
  reported here; automated promotion is Change 7).
- Any model/feature/calibrator change. The candidate bundle from
  Change 3 is frozen; a bad test verdict sends us back to a new
  change with new data discipline, not to test-set tuning.
- Per-request SHAP or other explanation machinery (reason codes
  are deterministic signal rules by design).

## Threats to validity

- **Invented costs:** every money number is conditional on
  §9.2 assumptions; sensitivity analysis bounds the claim, and
  the report leads with that caveat.
- **Simulator separability:** Tune PR-AUC 0.98 will likely make
  test cost savings look enormous. On-Sparkov claim only;
  counterfactual-history optimism (blocked fraud would not have
  generated later velocity) inflates apparent performance.
- **Policy-split cap fitting:** multipliers tuned to Policy rates
  may not hold exactly on Test; test review/block rates are
  reported against caps, drift and all.
- **Bootstrap scope:** cluster bootstrap captures card-level
  sampling uncertainty, not simulator-to-reality gap, cost
  parameter uncertainty (sensitivity covers that separately), or
  temporal drift.
- **Cold-start sample:** 20k sampled rows, truncated-history
  rescoring via the online path; an estimate, labelled as such.

## Acceptance gate

1. `pytest` green (policy arithmetic hand-computed incl.
   break-even behaviour, cap derivation on synthetic scores,
   reason-code determinism, cost accounting identities);
   `ruff` clean; `openspec validate --all` passes.
2. Policy derived on Policy split with caps holding there;
   `policy.json` frozen with provenance.
3. Test evaluation run once; report contains ranking, operating
   points, calibration gate verdict, money table with bootstrap
   CIs, sensitivity table, slices, cold-start degradation —
   whatever the numbers say.
