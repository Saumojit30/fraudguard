# Tasks: training and calibration

Implementation starts only after author approval of this proposal
(including Decisions 1–3). Gate = proposal.md Acceptance gate.
Check items off as verified, with evidence noted next to the item.

## A. Setup and data guard

- [x] A.1 Add scikit-learn / lightgbm / imbalanced-learn to
      requirements; install in venv; record versions
- [x] A.2 `src/fraudguard/models/data.py`: load features, verify
      dataset hash vs. split manifest, partition by split, drop
      policy/test before candidate code runs

## B. Candidates

- [x] B.1 Rules baseline (Train-quantile thresholds, documented
      weights) + Tune ranking metrics
- [x] B.2 Logistic Regression pipeline (impute/scale/one-hot fit on
      Train only), class_weight variants, coefficient sign check
- [x] B.3 LightGBM bounded random search ≤ 30 trials, early
      stopping on Tune PR-AUC, every trial logged; winner selected
      by Tune PR-AUC; scale_pos_weight trade-off reported
- [x] B.4 SMOTE ablation (imblearn pipeline, Train-only resampling,
      winner hyperparameters, scale_pos_weight=1); verdict vs.
      pre-registered expectation

## C. Calibration

- [x] C.1 `models/calibration.py`: Platt + isotonic, 5-fold CV
      inside Calibrate, OOF Brier selection, ECE + reliability bins
      (full range and decision range), refit winner on full
      Calibrate

## D. Artifacts and run records

- [x] D.1 Run-record JSON writer (config, seed, hashes, versions,
      Tune metrics, calibration OOF); no policy/test fields
- [x] D.2 Candidate artifact bundle save/load with SHA-256
      verification and feature-schema version check

## E. Tests

- [x] E.1 Split discipline: training entry drops policy/test;
      run records contain no policy/test metrics
- [x] E.2 Pipeline fit-scope: imputer/scaler statistics equal
      Train-only values, not full-data values
- [x] E.3 SMOTE isolation: Tune/Calibrate counts and prevalence
      unchanged by the ablation pipeline
- [x] E.4 Calibration: synthetic miscalibrated scores — calibrated
      OOF Brier/ECE improve; selection picks the better calibrator
- [x] E.5 Artifact round-trip: save → load → identical predictions;
      corrupted checksum and wrong schema version both refused
- [x] E.6 Fixture smoke: full train/calibrate path on synthetic
      fixture completes and beats rules baseline on Tune PR-AUC

## F. Real-data run and closing

- [x] F.1 Train all candidates on real splits; Tune metrics table;
      trial distribution and wall times recorded
- [x] F.2 Permutation-importance sanity on Tune sample; dominance
      check written up
- [x] F.3 Calibration OOF report (Brier/ECE before/after, bins);
      artifact bundle saved + verified
- [x] F.4 `pytest` green, `ruff` clean, `openspec validate --all`
      passes — outputs recorded
- [x] F.5 Commit with receipts; report gate to author before
      proposing Change 4; archive only on author approval

## Gate evidence (2026-12-23)

- pytest: **47 passed** (7 new model tests), ruff clean,
  openspec validate 5/5. Policy/test never loaded (parquet filter
  pushdown + partition drop, asserted in tests).
- Search budget: 12 trials, not 30 — fit speed on 1.5 shared CPUs
  (Decision 2: budget is time). Two earlier 30/15-trial attempts
  were stopped after ~22/~8 min in the first trials; rounds capped
  at 600, early-stop 50, learning-rate range 0.04-0.15, trial log
  persisted incrementally. Total search wall 1,334s.
- Tune metrics (277,859 rows, 1,735 fraud, prevalence 0.62%):
  rules PR-AUC 0.1705; logistic plain 0.6626; logistic balanced
  0.4478 (ROC-AUC higher, PR-AUC much worse — class weighting
  hurt ranking here); **LightGBM winner 0.9807** (trial 9,
  scale_pos_weight=1, 30 leaves, 595 iterations — near the 600
  cap, recorded); SMOTE ablation 0.9800.
- SMOTE verdict vs pre-registered expectation: essentially a tie
  (PR-AUC -0.0007, precision@top2% identical 0.3114), not the
  clear harm predicted, and no gain either. Rejected on
  complexity: no benefit, extra machinery.
- scale_pos_weight: winner used 1.0; heavy weighting (176) won
  some long trials but the best spw=1 trial beat them. No
  monotonic benefit observed.
- Calibration (Calibrate split, 933 positives): isotonic chosen
  by OOF Brier 0.000693 vs Platt 0.000694 (near-tie); OOF ECE
  0.000165 vs 0.000798 uncalibrated; decision-range ECE 0.0039
  vs 0.113 uncalibrated. Artifact bundle
  artifacts/candidate-20261223T014011-a5b1bb5a saved + verified.
- Importance dominance investigation (triggered: log_amount
  56.8% of positive permutation drop): log_amount alone has Tune
  PR-AUC 0.199 — not a leakage feature; amount and category are
  authorization-time facts. Dominance reflects Sparkov's fraud
  profile (fraud median amount ~e^5.96 vs legit e^3.88, category
  concentration), i.e. simulator separability, plus
  amount x category interactions. Brittleness if fraud amounts
  shift is a drift-monitoring concern (Change 7), recorded here.
  merchant_category second (drop 0.465), velocity_sum_24h third
  (0.115) — history features do contribute beyond amount.
- All results are on-Sparkov claims; test split untouched.
