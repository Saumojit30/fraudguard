# cost-policy Specification

## Purpose

Amount-aware expected-cost APPROVE/REVIEW/BLOCK decisions under
capacity caps, derived on the Policy split and frozen. Source:
PRD §9.

## ADDED Requirements

### Requirement: Decisions minimize expected cost

Given calibrated probability and amount, the decision SHALL be
the argmin of the PRD §9.2 expected costs, so large amounts are
reviewed/blocked at far lower probabilities than small ones.

#### Scenario: Break-even behaviour

- **WHEN** p = 0.05 at amount $500 vs. amount $10 under defaults
- **THEN** the $500 transaction is not approved and the $10
  transaction is approved

### Requirement: Capacity caps derived on Policy only

Review/block multipliers SHALL be the smallest values (log-grid
search) making review rate ≤ 2% and block rate ≤ 0.5% on the
Policy split, frozen into `policy.json` with cost parameters and
provenance. Test data SHALL NOT influence multipliers.

#### Scenario: Cap derivation audit

- **WHEN** policy.json is inspected
- **THEN** it records multipliers, caps, Policy decision rates,
  bundle run_id, and dataset hash

### Requirement: Reason codes are deterministic signal rules

Every REVIEW/BLOCK decision SHALL carry up to 3 reason codes from
deterministic feature-deviation rules; identical features produce
identical codes.

#### Scenario: Reason code determinism

- **WHEN** the same feature vector is evaluated twice
- **THEN** the reason codes are identical and at most 3
