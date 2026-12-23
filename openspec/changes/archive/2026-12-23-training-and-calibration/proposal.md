# Training and calibration — candidates with honest selection

## Why

PRD §7–§8. Features exist and are parity-proven (Change 2). This
change trains the candidate progression — rules baseline, logistic
regression, LightGBM, SMOTE ablation — under a protocol where every
fitted statistic touches only its designated split, and calibrates
the chosen candidate on its own split, because Change 4's decision
policy multiplies probability by money: an uncalibrated score makes
that arithmetic fiction.

Split discipline for this change: **Train** fits models/pipelines,
**Tune** selects hyperparameters and the primary candidate,
**Calibrate** fits/selects the calibrator. **Policy and Test are not
read at all** in this change — no metrics, no peeking. Their first
use is Change 4 (policy derivation) and the single frozen-candidate
test evaluation.

## What Changes

- Dependencies: `scikit-learn`, `lightgbm`, `imbalanced-learn`
  (SMOTE ablation only) added to requirements; versions recorded in
  every run record.
- `src/fraudguard/models/` — candidate definitions and training:
  - **Rules baseline** (no ML): transparent rule set (amount/night/
    velocity/novelty conditions) emitting a risk score, so "ML beats
    what?" has an honest answer. Thresholds set from Train quantiles,
    documented, not tuned on Tune.
  - **Logistic Regression** (L2; `class_weight` ∈ {none, balanced}):
    sklearn pipeline — train-fit median imputation, scaling, one-hot
    category/channel. Coefficients sanity-checked for sign vs.
    domain expectations.
  - **LightGBM** (primary): native categorical + NaN handling,
    `scale_pos_weight` ∈ {1, sqrt(neg/pos), neg/pos}, bounded
    random search (≤ 30 trials) on Tune PR-AUC with early stopping
    on Tune; search space and budget recorded before running.
  - **SMOTE ablation**: one run, imblearn pipeline resampling Train
    only, reported whatever the result. Prior expectation recorded
    in advance (PRD §7.1): it will hurt precision/calibration.
- `src/fraudguard/models/calibration.py` — Platt vs. isotonic,
  selected by **5-fold cross-validation inside the Calibrate split**
  (out-of-fold Brier + ECE), then refit on full Calibrate. This
  strengthens PRD §8's "select on Calibrate Brier": selecting on the
  same rows the calibrator fit would favour isotonic's overfit.
  Reliability data (10-bin) reported from out-of-fold predictions.
- Run records: structured JSON per run (config, seed, data hash,
  git SHA, split cuts, library versions, Tune metrics, artifact
  hash) under `artifacts/runs/` (gitignored). No MLflow server
  dependency; the JSON record is the reproducibility anchor
  (Decision 3).
- Candidate artifact bundle: chosen model + calibrator + feature
  schema version + metadata, checksum-verified on save/load,
  under `artifacts/` (gitignored). No promotion logic yet — that is
  Change 4/7's gated path.
- Metrics reported per candidate on Tune: PR-AUC (primary),
  ROC-AUC, recall at 1% FPR (with the prevalence caveat from the
  original review), precision in top 2% scored. Calibration:
  out-of-fold Brier/ECE before vs. after, reliability bins.
- Leakage/importance sanity: permutation importance on a Tune
  sample; any single feature with implausible dominance triggers
  investigation before results are reported (PRD §7.2).

## Decisions framed for approval (recommendations are the defaults)

1. **Merchant prior-fraud-rate feature:** keep **off** for v1. It is
   label-derived and needs the 30-day label-availability lag
   machinery; fs-1 already separates strongly (amount ratio median
   8.67 vs 1.00). Revisit as a measured ablation after Change 4 if
   the cost policy shows headroom. (Adding it now would also change
   the feature schema mid-flight.)
2. **Search budget:** ≤ 30 LightGBM trials (PRD cap is 40), early
   stopping on Tune, wall-clock recorded per trial. If one fit is
   slow on this VM, the trial count shrinks — the budget is time,
   not a number to hit.
3. **Run tracking:** structured JSON records now; MLflow only if a
   later change needs a registry UI. The record format carries
   everything MLflow would (config, hashes, metrics, versions).

## Out of scope

- Decision policy, thresholds, cost evaluation, test-split
  evaluation (Change 4 — test is touched once, there).
- Serving/API, promotion gate, shadow scoring (Changes 5/7).
- Random Forest / XGBoost / sequence models (PRD: only if results
  pose a specific question they would answer).
- Feature selection by test performance — there is no test
  performance in this change, by construction.

## Threats to validity

- **Tune overfitting:** 30 trials against one Tune split (277,859
  rows, 1,735 fraud) can overfit PR-AUC by selection. Mitigated by
  the bounded budget, early stopping, and reporting the trial
  distribution, not just the winner; final judgement is the
  untouched test split in Change 4.
- **Calibration selection bias:** addressed by CV-inside-Calibrate
  (above); out-of-fold ECE is still an estimate on ~933 positives,
  reported with its bin counts.
- **Simulator artefacts:** Sparkov fraud is generated from profiles;
  amount-ratio separation may be cleaner than real fraud. Results
  are "on Sparkov" claims, stated as such in every report.
- **Determinism limits:** LightGBM threading can break exact
  reproducibility; seed + data hash + versions are the anchor,
  recorded per run (PRD §7.2).
- **SMOTE leakage trap:** resampling must live inside the pipeline
  fit on Train only; a test asserts Tune/Calibrate row counts and
  prevalence are untouched by the ablation.

## Acceptance gate

1. `pytest` green (pipeline fit-scope, SMOTE isolation, calibration
   CV, artifact checksum round-trip, run-record completeness);
   `ruff` clean; `openspec validate --all` passes.
2. All four candidates trained; Tune metrics table reported with
   the SMOTE verdict against its pre-registered expectation.
3. Primary candidate + calibrator chosen by the stated rules
   (Tune PR-AUC; Calibrate out-of-fold Brier), artifact bundle
   saved and checksum-verified, run records complete.
4. Policy and Test splits verifiably unread: training code paths
   filter by split name and a test asserts no run record contains
   policy/test metrics.
