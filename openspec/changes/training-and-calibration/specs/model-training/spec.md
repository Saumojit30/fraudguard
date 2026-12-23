# model-training Specification

## Purpose

Train candidate fraud models under split discipline: Train fits,
Tune selects, Policy/Test untouched until Change 4. Source:
PRD §5, §7.

## ADDED Requirements

### Requirement: Policy and test splits are unread during training

The training entry point SHALL partition features by split and
drop policy/test rows before any candidate code runs. Run records
SHALL contain no policy/test metrics.

#### Scenario: Run record audit

- **WHEN** any candidate run record is inspected
- **THEN** it contains train/tune (and calibrate, where relevant)
  metrics only

### Requirement: Fitted statistics come from Train only

Imputation, scaling, encoding, rules thresholds, and resampling
SHALL be fit on the Train split only, inside pipeline objects that
are saved whole.

#### Scenario: Imputer statistics check

- **WHEN** the logistic pipeline is fit
- **THEN** its imputer medians equal Train-only medians, not
  full-dataset medians

#### Scenario: SMOTE isolation

- **WHEN** the SMOTE ablation pipeline is fit
- **THEN** Tune and Calibrate row counts and prevalence are
  unchanged

### Requirement: Bounded, logged hyperparameter search

LightGBM search SHALL run at most the approved trial budget,
select on Tune PR-AUC with early stopping on Tune, and log every
trial's config and score.

#### Scenario: Trial log completeness

- **WHEN** the search finishes
- **THEN** the run record contains every trial, and the winner is
  the argmax of Tune PR-AUC among them

### Requirement: Dataset identity guard

Training SHALL refuse to run when the feature dataset hash differs
from the split manifest hash.

#### Scenario: Mismatched features refused

- **WHEN** training is pointed at features built from different data
- **THEN** it fails explicitly before fitting anything
