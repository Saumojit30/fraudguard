# Design: cost policy and evaluation

Source: PRD §9 (policy), §10 (evaluation), §8 (calibration gate).
Frozen inputs: Change 3 artifact bundle
(`artifacts/candidate-20261223T014011-a5b1bb5a`, checksum-verified
on load), fs-1 features, split manifest. Amounts and card tokens
join from the canonical frame by `transaction_id` (features carry
only log amount; money arithmetic uses exact amounts).

## Cost model (PRD §9.2, defaults are assumptions)

```text
E[APPROVE] = p * ((1 - recovery) * A + fee)
E[REVIEW]  = review_cost * m_review
             + p * residual * ((1 - recovery) * A + fee)
E[BLOCK]   = (1 - p) * (block_base + block_pct * A) * m_block
decision   = argmin expected cost
```

Defaults: fee $15, recovery 0.20, review_cost $5, residual 0.10,
block_base $25, block_pct 0.02. Multipliers `m_review`, `m_block`
start at 1 and are raised only as needed for capacity caps.

Break-even intuition the tests pin down: at $10, approving is
cheap unless p is large (~33% vs review); at $500, review wins
from ~1%. Any single probability threshold gets both wrong.

## Cap derivation (Policy split only)

- Score Policy rows with frozen model + calibrator.
- Search `m_review` over a log grid (1 → 1000) for the smallest
  value with review rate ≤ 2%; then `m_block` similarly for block
  rate ≤ 0.5% (block search after review, since raising review
  cost pushes some rows to block). Iterate the pair twice; report
  final Policy rates. Monotone: raising a multiplier never
  increases that action's rate (asserted in tests on synthetic
  scores).
- Freeze `policy.json`: cost params, multipliers, caps, Policy
  rates, bundle run_id, dataset hash, git SHA, policy version
  `pol-1`. The API change (5) loads exactly this file.

## Realized cost accounting (evaluation)

Per transaction, given decision, label, amount:

| Decision | Fraud | Legit |
|---|---|---|
| APPROVE | (1-recovery)*A + fee | 0 |
| REVIEW | review_cost + residual*((1-recovery)*A + fee) | review_cost |
| BLOCK | 0 | block_base + block_pct*A |

Review-fraud cost uses the expected residual (not a coin flip) so
comparisons are not noise. Baselines:

- **Approve-all:** every row APPROVE.
- **Rules:** Change 3 rules score with a-priori mapping
  score ≥ 4 → BLOCK, ≥ 2 → REVIEW, else APPROVE (fixed here,
  before seeing test; not derived from Policy or Test).
- **ML @ 0.50:** calibrated p ≥ 0.5 → BLOCK, else APPROVE
  (the naive threshold deployment).
- **ML + policy:** frozen `policy.json` decisions.

Savings = best baseline cost − policy cost, per 10k transactions,
with cluster-bootstrap CI. If CI includes zero, the report says
savings are not established, whatever the point estimate.

## Bootstrap

Cluster bootstrap by `card_token`: resample test cards with
replacement (all rows of a sampled card included, multiplicity
preserved), 500 replicates, seed 42. Recompute PR-AUC and
policy-vs-best-baseline cost difference per replicate; percentile
95% CIs. Rows from one card are correlated (same fraud burst), so
row bootstrap would understate uncertainty — the exact mistake
this design refuses.

## Sensitivity

- Cost grid: review_cost ∈ {2, 5, 20} × block_base ∈ {10, 25, 50}.
  Per scenario, multipliers re-derived on Policy under that
  scenario's costs, then test cost/decision rates evaluated.
  This answers "if our invented costs are wrong, does the policy
  still win, and what breaks first?"
- Prevalence reweighting {0.1%, 0.5%, 2%}: weight fraud/legit
  rows to target prevalence; report precision at policy alert
  rate, review load per 10k, and cost per 10k. At 0.1% the same
  alert rate is mostly false alarms — stated plainly (PRD §10.3).

## Slices

Amount bands (<$25, $25–100, $100–500, >$500), channel, category,
night/day, history depth (0, 1–20, >20), merchant novelty.
Per slice: rows, fraud rate, review/block rates, recall
(fraud not approved / all fraud), precision among alerted.
Small slices flagged by count, not hidden.

## Cold-start simulation

Sample 20k test rows (seed 42, stratified by label). For each,
recompute features via the online path (`compute_features`) with
history truncated to the card's first N prior transactions,
N ∈ {0, 5, 20}: prior rows = first N (velocity windows then
naturally empty if they are old), summary from first N. Score
with frozen model + calibrator + policy; report PR-AUC and cost
per 10k vs. full-history on the same sample. This is the honest
new-card estimate Sparkov's long histories otherwise hide.

## Reason codes

Deterministic rules over fs-1 features, max 3, ordered by signal
strength: `AMOUNT_{k}X_CARD_MEDIAN` (ratio ≥ 3, k rounded),
`VELOCITY_1H_HIGH` (count_1h ≥ 3), `VELOCITY_24H_HIGH`
(sum_24h ≥ $1000), `NEW_MERCHANT_FOR_CARD`, `NEW_CATEGORY_FOR_CARD`,
`GEO_VELOCITY_HIGH` (> 500 km/h), `NIGHT_ONLINE_HIGH_AMOUNT`
(night + online + amount ≥ $200), `FIRST_TRANSACTION_FOR_CARD`.
Same features in → same codes out; unit-tested.

## Alternatives considered

- **Two global thresholds tuned on Policy:** rejected in the
  original review — amount-blind, contradicts the cost structure.
- **Direct cost-sensitive training** (sample weights = amount):
  conflates ranking with decision; calibration + explicit policy
  keeps each stage auditable and lets ops change costs without
  retraining.
- **Row bootstrap:** rejected, understates uncertainty under
  card-level correlation.
- **Re-deriving multipliers on Test for sensitivity:** rejected —
  that would be test fitting; Policy re-derivation per scenario
  is the honest version.
