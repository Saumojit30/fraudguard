# evaluation Specification

## Purpose

Single frozen test evaluation with money metrics, uncertainty,
sensitivity, slices, and cold-start simulation. Source: PRD §10.

## ADDED Requirements

### Requirement: Test split evaluated once, frozen

The test evaluation SHALL run once with the Change 3 bundle and
frozen policy.json. No parameter, multiplier, or threshold may be
adjusted from test results within this change.

#### Scenario: Frozen inputs

- **WHEN** evaluation runs
- **THEN** bundle checksums verify and policy.json provenance
  matches the bundle run_id and dataset hash

### Requirement: Savings claims carry cluster-bootstrap CIs

Money savings vs. the best baseline SHALL be reported with a
95% cluster-bootstrap (by card) confidence interval. If the CI
includes zero, savings SHALL be reported as not established.

#### Scenario: CI reporting

- **WHEN** the money table is produced
- **THEN** cost per 10k for all four strategies and the savings
  CI are present

### Requirement: Sensitivity and prevalence realism are mandatory

The report SHALL include the cost-parameter grid (multipliers
re-derived on Policy per scenario) and prevalence reweighting to
0.1%/0.5%/2% with precision and review-load impact.

#### Scenario: Sensitivity table completeness

- **WHEN** the report is written
- **THEN** all 9 cost scenarios and 3 prevalence levels appear

### Requirement: Calibration gate verdict stated

Test Brier/ECE and reliability bins SHALL be reported with an
explicit pass/fail against the PRD §8 test-ECE ≤ 0.02 target.

#### Scenario: Gate verdict

- **WHEN** evaluation completes
- **THEN** the report states the test ECE and gate verdict
