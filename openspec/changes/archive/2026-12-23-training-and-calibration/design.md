# Design: training and calibration

Source: PRD §7 (modelling), §8 (calibration), §5 (split discipline,
label lag), §11 (leakage). Inputs: `data/processed/features.parquet`
(fs-1, Change 2) with frozen `split` column; dataset hash
`12c06a0b…` must match the split manifest or training refuses —
same guard as the feature build.

## Split usage (enforced in code, asserted in tests)

| Split | Rows / fraud | Used for |
|---|---|---|
| train | 926,197 / 5,223 | fit pipelines, models, rules thresholds, SMOTE |
| tune | 277,859 / 1,735 | hyperparameter search, candidate selection, importance sanity |
| calibrate | 185,240 / 933 | calibrator CV selection + refit |
| policy | 185,239 / 836 | **not read** (Change 4) |
| test | 277,859 / 924 | **not read** (Change 4, once) |

The training entry point loads features and immediately partitions
by split; policy/test frames are dropped before any candidate code
runs, and run records contain no policy/test fields. This makes
"we didn't peek" a code property, not a promise.

## Candidates

### Rules baseline
Deterministic score from transparent conditions, thresholds from
Train quantiles (recorded in the run record): e.g. amount ratio >
train q99, velocity_count_1h ≥ 3, night + online + merchant
novelty, geo-velocity > 500 km/h. Score = weighted sum of fired
rules (weights fixed a priori, documented). Not a probability;
excluded from calibration, included in Tune ranking metrics and
later cost comparison.

### Logistic Regression
sklearn `Pipeline`: `ColumnTransformer` (numeric: median impute +
standard scale; categorical: one-hot, handle_unknown=ignore) →
`LogisticRegression(C=1.0, max_iter=1000)`. Variants:
`class_weight` ∈ {None, "balanced"}. All transformers fit on Train
only — the pipeline object is the unit that gets saved, so serving
cannot refit anything.

### LightGBM (primary)
Native categorical (`merchant_category`, `channel` as pandas
category dtype), NaN passthrough. Fixed: `objective=binary`,
`seed=42`, `deterministic` notes recorded. Search (≤ 30 trials,
random, seed-fixed sampler): `num_leaves` 15–127, `learning_rate`
0.02–0.1, `min_data_in_leaf` 20–200, `feature_fraction` 0.7–1.0,
`bagging_fraction` 0.7–1.0 with `bagging_freq=1`, `lambda_l2`
1e-3–10 (log), `scale_pos_weight` ∈ {1, sqrt(neg/pos)≈13.3,
neg/pos≈176}. Early stopping on Tune PR-AUC (100 rounds, cap
2000). Every trial logged; winner = best Tune PR-AUC. The
scale_pos_weight trade-off (ranking vs. calibration damage) is
reported from the trial table, not assumed.

### SMOTE ablation
imblearn `Pipeline`: same preprocessing as LR → `SMOTE`
(sampling_strategy=0.1, k_neighbors=5, seed 42) → LightGBM with
the winning hyperparameters but `scale_pos_weight=1` (isolating
the resampling effect). One run. Pre-registered expectation
(PRD §7.1): worse precision/calibration than the primary. Reported
either way; if it wins, that is a finding to investigate, not a
quiet swap.

## Calibration

- Input: primary candidate's raw scores on Calibrate.
- Candidates: Platt (`LogisticRegression` on logit of raw score,
  clipped) and isotonic (`IsotonicRegression`, out_of_bounds=clip).
- Selection: 5-fold CV **inside Calibrate** (stratified, seed 42 —
  calibrator fitting is not time-ordered modelling; folds are for
  honest selection only). Out-of-fold Brier decides; ECE and
  reliability bins reported OOF for both, before vs. after.
- Refit winner on full Calibrate; freeze into artifact bundle.
- ECE: 10 equal-width bins on [0,1] plus a decision-range report
  (p ∈ [0.001, 0.5], PRD §8) since most mass sits near zero.
  Bin counts always shown — an ECE over empty bins is fiction.
- The PRD §8 gate (test ECE ≤ 0.02 TARGET) is evaluated in
  Change 4 when test is touched; this change reports OOF ECE as
  the leading indicator and does not claim the gate.

## Artifact bundle and run records

`artifacts/candidate-<run_id>/`:
- `model.joblib` (pipeline or LightGBM booster wrapper),
  `calibrator.joblib`, `metadata.json` (feature schema version,
  feature columns, candidate config, seed, data hash, git SHA,
  split cuts, library versions, Tune metrics, calibration OOF
  metrics), `SHA256SUMS` over the bundle; load verifies checksums
  and feature-schema version before returning anything.
- joblib files are gitignored artifacts, never committed (original
  review point: no model binaries in git).
- `artifacts/runs/<run_id>.json` per candidate/trial-set with the
  same provenance fields. `run_id` = timestamp + short config hash.

## Importance / leakage sanity

Permutation importance (PR-AUC drop) on a 50k Tune sample for the
winner; LR coefficient signs checked against expectations
(velocity, novelty, amount ratio positive). Any feature whose
permutation drop dwarfs all others (> 50% of total drop) triggers
a written investigation in the gate report before results are
presented as final.

## Alternatives considered

- **MLflow now:** deferred (Decision 3) — a tracking server is
  operational weight; JSON records carry the same provenance and
  diff cleanly.
- **Optuna for search:** deferred — a seed-fixed random sampler
  over a recorded space is auditable and dependency-light; 30
  trials do not need a study database.
- **Calibrating on Tune:** rejected — Tune already selected
  hyperparameters; reusing it for calibration would bias both.
  That is what the Calibrate split exists for.
- **Merchant fraud-rate feature now:** deferred (Decision 1) —
  label-lag machinery + schema change; measured ablation later if
  warranted.
