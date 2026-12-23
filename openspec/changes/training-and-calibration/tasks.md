# Tasks: training and calibration

Implementation starts only after author approval of this proposal
(including Decisions 1–3). Gate = proposal.md Acceptance gate.
Check items off as verified, with evidence noted next to the item.

## A. Setup and data guard

- [ ] A.1 Add scikit-learn / lightgbm / imbalanced-learn to
      requirements; install in venv; record versions
- [ ] A.2 `src/fraudguard/models/data.py`: load features, verify
      dataset hash vs. split manifest, partition by split, drop
      policy/test before candidate code runs

## B. Candidates

- [ ] B.1 Rules baseline (Train-quantile thresholds, documented
      weights) + Tune ranking metrics
- [ ] B.2 Logistic Regression pipeline (impute/scale/one-hot fit on
      Train only), class_weight variants, coefficient sign check
- [ ] B.3 LightGBM bounded random search ≤ 30 trials, early
      stopping on Tune PR-AUC, every trial logged; winner selected
      by Tune PR-AUC; scale_pos_weight trade-off reported
- [ ] B.4 SMOTE ablation (imblearn pipeline, Train-only resampling,
      winner hyperparameters, scale_pos_weight=1); verdict vs.
      pre-registered expectation

## C. Calibration

- [ ] C.1 `models/calibration.py`: Platt + isotonic, 5-fold CV
      inside Calibrate, OOF Brier selection, ECE + reliability bins
      (full range and decision range), refit winner on full
      Calibrate

## D. Artifacts and run records

- [ ] D.1 Run-record JSON writer (config, seed, hashes, versions,
      Tune metrics, calibration OOF); no policy/test fields
- [ ] D.2 Candidate artifact bundle save/load with SHA-256
      verification and feature-schema version check

## E. Tests

- [ ] E.1 Split discipline: training entry drops policy/test;
      run records contain no policy/test metrics
- [ ] E.2 Pipeline fit-scope: imputer/scaler statistics equal
      Train-only values, not full-data values
- [ ] E.3 SMOTE isolation: Tune/Calibrate counts and prevalence
      unchanged by the ablation pipeline
- [ ] E.4 Calibration: synthetic miscalibrated scores — calibrated
      OOF Brier/ECE improve; selection picks the better calibrator
- [ ] E.5 Artifact round-trip: save → load → identical predictions;
      corrupted checksum and wrong schema version both refused
- [ ] E.6 Fixture smoke: full train/calibrate path on synthetic
      fixture completes and beats rules baseline on Tune PR-AUC

## F. Real-data run and closing

- [ ] F.1 Train all candidates on real splits; Tune metrics table;
      trial distribution and wall times recorded
- [ ] F.2 Permutation-importance sanity on Tune sample; dominance
      check written up
- [ ] F.3 Calibration OOF report (Brier/ECE before/after, bins);
      artifact bundle saved + verified
- [ ] F.4 `pytest` green, `ruff` clean, `openspec validate --all`
      passes — outputs recorded
- [ ] F.5 Commit with receipts; report gate to author before
      proposing Change 4; archive only on author approval
