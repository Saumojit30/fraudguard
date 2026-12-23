# Tasks: cost policy and evaluation

Implementation starts only after author approval of this proposal
(including Decisions 1–3). Gate = proposal.md Acceptance gate.
Check items off as verified, with evidence noted next to the item.
**Test split is touched once, in F.2, with everything frozen.**

## A. Policy module

- [ ] A.1 `src/fraudguard/policy/costs.py`: `CostParams` (PRD
      defaults), expected-cost formulas, `decide(p, amount, params,
      multipliers)`, realized-cost accounting
- [ ] A.2 `policy/derive.py`: multiplier search on Policy scores
      for review ≤ 2% / block ≤ 0.5% caps; `policy.json` freeze
      with provenance
- [ ] A.3 `policy/reasons.py`: deterministic reason codes, max 3,
      ordered

## B. Evaluation module

- [ ] B.1 `src/fraudguard/evaluation/metrics.py`: operating
      points, decision rates, money table (4 strategies), slices
- [ ] B.2 Cluster bootstrap by card (500, seed 42): PR-AUC and
      cost-difference CIs
- [ ] B.3 Sensitivity: cost grid with Policy re-derivation,
      prevalence reweighting
- [ ] B.4 Cold-start truncation rescoring (20k sample, N ∈
      {0,5,20}) via online feature path
- [ ] B.5 `scripts/evaluate.py`: derive policy on Policy, freeze,
      single test evaluation, write JSON + Markdown report

## C. Tests

- [ ] C.1 Policy arithmetic hand-computed, incl. $10 vs $500
      break-even behaviour and multiplier monotonicity
- [ ] C.2 Cap derivation on synthetic scores: caps hold, smallest
      multipliers chosen
- [ ] C.3 Realized-cost identities: approve-all cost equals
      hand-computed fraud loss; perfect policy bounds
- [ ] C.4 Reason codes deterministic, max 3, correct triggers
- [ ] C.5 Bootstrap: cluster resampling preserves card grouping;
      CI contains point estimate on synthetic data
- [ ] C.6 Fixture end-to-end: derive + evaluate on synthetic
      splits completes; report structure complete

## D. Real run and closing

- [ ] D.1 Derive policy on Policy split; caps and multipliers
      recorded; `policy.json` frozen
- [ ] D.2 **Single test evaluation**; report written with ranking,
      calibration gate verdict, money + CIs, sensitivity, slices,
      cold-start — numbers as they fall
- [ ] D.3 `pytest` green, `ruff` clean, `openspec validate --all`
      passes — outputs recorded
- [ ] D.4 Commit with receipts; report gate to author before
      proposing Change 5; archive only on author approval
