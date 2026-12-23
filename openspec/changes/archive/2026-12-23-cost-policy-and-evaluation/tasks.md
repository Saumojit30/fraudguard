# Tasks: cost policy and evaluation

Implementation starts only after author approval of this proposal
(including Decisions 1–3). Gate = proposal.md Acceptance gate.
Check items off as verified, with evidence noted next to the item.
**Test split is touched once, in D.2, with everything frozen.**

## A. Policy module

- [x] A.1 `src/fraudguard/policy/costs.py`: `CostParams` (PRD
      defaults), expected-cost formulas, `decide(p, amount, params,
      multipliers)`, realized-cost accounting
- [x] A.2 `policy/derive.py`: multiplier search on Policy scores
      for review ≤ 2% / block ≤ 0.5% caps; `policy.json` freeze
      with provenance
- [x] A.3 `policy/reasons.py`: deterministic reason codes, max 3,
      ordered

## B. Evaluation module

- [x] B.1 `src/fraudguard/evaluation/metrics.py`: operating
      points, decision rates, money table (4 strategies), slices
- [x] B.2 Cluster bootstrap by card (500, seed 42): PR-AUC and
      cost-difference CIs
- [x] B.3 Sensitivity: cost grid with Policy re-derivation,
      prevalence reweighting
- [x] B.4 Cold-start truncation rescoring (20k sample, N ∈
      {0,5,20}) via online feature path
- [x] B.5 `scripts/evaluate.py`: derive policy on Policy, freeze,
      single test evaluation, write JSON + Markdown report

## C. Tests

- [x] C.1 Policy arithmetic hand-computed, incl. $10 vs $500
      break-even behaviour and multiplier monotonicity
- [x] C.2 Cap derivation on synthetic scores: caps hold, smallest
      multipliers chosen
- [x] C.3 Realized-cost identities: approve-all cost equals
      hand-computed fraud loss; perfect policy bounds
- [x] C.4 Reason codes deterministic, max 3, correct triggers
- [x] C.5 Bootstrap: cluster resampling preserves card grouping;
      CI contains point estimate on synthetic data
- [x] C.6 Fixture end-to-end: derive + evaluate on synthetic
      splits completes; report structure complete

## D. Real run and closing

- [x] D.1 Derive policy on Policy split; caps and multipliers
      recorded; `policy.json` frozen
- [x] D.2 **Single test evaluation**; report written with ranking,
      calibration gate verdict, money + CIs, sensitivity, slices,
      cold-start — numbers as they fall
- [x] D.3 `pytest` green, `ruff` clean, `openspec validate --all`
      passes — outputs recorded
- [x] D.4 Commit with receipts; report gate to author before
      proposing Change 5; archive only on author approval

## Gate evidence (2026-12-23)

- pytest: **54 passed** (7 new policy/evaluation tests), ruff
  clean, openspec validate 7/7.
- Policy derivation: multipliers **1.0 / 1.0** — caps already hold
  unconstrained on Policy (review 0.35% vs 2% cap, block 0.42% vs
  0.5% cap). The model is confident enough that expected-cost
  decisions rarely land in REVIEW. Frozen as pol-1 in
  artifacts/policy.json. (Cap machinery still exercised in tests
  and in the $20-review-cost sensitivity scenario, where the block
  multiplier rises to 1.33.)
- Frozen test (277,859 rows, 924 fraud, 0.333%): PR-AUC **0.9508**
  (prevalence baseline 0.0033; Tune was 0.9807 — the drop is the
  honest generalization gap), ROC-AUC 0.9988, recall@FPR
  0.1/0.5/1% = 0.939/0.971/0.990. Alert precision 0.516, recall
  0.952, test rates approve 99.39% / review 0.30% / block 0.32%.
- Calibration gate: test ECE **0.000062**, Brier 0.000506 —
  **PASS** vs 0.02 target.
- Money per 10k (assumed costs): approve-all $14,415; rules
  $8,182; ML@0.50 $1,125; **ML+policy $432**. Savings vs best
  baseline $692/10k, 95% cluster-bootstrap CI [$379, $1,008]
  (500 resamples, 914 cards) — excludes zero. PR-AUC CI
  [0.939, 0.970].
- Sensitivity: policy cost $313-$754/10k across the 9 cost
  scenarios, always far below approve-all; conclusion does not
  hinge on invented costs. Prevalence 0.1%: precision@alert
  falls to 0.242, alerts 39/10k; 2%: precision 0.867, alerts
  220/10k.
- Cold start (18,924-row stratified sample, 4.9% prevalence —
  within-sample comparison only): PR-AUC full history 0.990 ->
  first-20 0.926 -> first-5 0.911 -> first-0 0.873; cost/10k
  $2,900 -> $7,635-$8,368 with block rate exploding to ~4%
  (model blocks what it cannot contextualize). New-card handling
  is a real deployment concern, quantified.
- Slices: >$500 band fraud rate 14.9%, alert 36.6%, recall 1.0;
  $25-100 recall only 0.647 (small-amount fraud largely approved
  by design — expected loss below review cost); unknown channel
  recall 0.845 vs online 0.992.
- Honesty note: first evaluate.py run crashed in cold-start
  (predict required label column) after computing test scores but
  before writing any report; bug fixed, identical frozen pipeline
  rerun. No parameter changed from test results.
- All results on-Sparkov; simulator separability and
  counterfactual history inflate savings.
