# point-in-time-features Specification

## Purpose

Compute `fs-1` transaction + cardholder-history features strictly
from prior transactions, identically offline (training) and online
(serving). Source: PRD §6, §11.

## ADDED Requirements

### Requirement: Features use strictly prior transactions only

Every history feature SHALL be computed from transactions of the
same card with timestamp strictly before the current transaction.
The current row and same-timestamp rows SHALL NOT contribute.

#### Scenario: Current row excluded from its own velocity

- **WHEN** a card's first transaction is scored
- **THEN** all velocity counts are 0, history depth is 0, merchant
  novelty is 1, and elapsed/deviation features are NaN

#### Scenario: Same-timestamp transactions do not see each other

- **WHEN** two transactions for one card share a timestamp
- **THEN** neither counts the other in velocity, novelty, or depth

#### Scenario: Window boundary is exclusive

- **WHEN** a prior transaction is exactly 24h old
- **THEN** it is excluded from 24h velocity and included in 7d velocity

### Requirement: Future data cannot change past features

Appending future transactions or shuffling future labels SHALL NOT
change any earlier row's feature vector.

#### Scenario: Future-invariance of features

- **WHEN** future-dated rows are appended and features are rebuilt
- **THEN** every original row's features are bit-identical

### Requirement: Offline and online features agree

Replaying transactions in timestamp order through the online path
(compute from history store, then append) SHALL reproduce the
offline feature vectors within 1e-9 relative tolerance.

#### Scenario: Fixture parity replay

- **WHEN** the full synthetic fixture is replayed online
- **THEN** every `fs-1` column matches the offline build

### Requirement: Cold start is explicit, not zero-risk

Undefined history quantities (elapsed time, amount deviation,
geo-velocity, days since first seen) SHALL be NaN for a card with
no prior transactions, with `is_first_transaction` and
`history_depth` identifying the cold-start state. True-zero
quantities (velocity counts/sums, distinct counts) SHALL be 0.

#### Scenario: First transaction feature vector

- **WHEN** a never-seen card transacts
- **THEN** counts are 0, novelty is 1, deviation/elapsed features
  are NaN, and `is_first_transaction` is 1

### Requirement: Feature build is bound to the split manifest

The offline build SHALL refuse to run when the canonical dataset
hash differs from the split manifest's dataset hash.

#### Scenario: Mismatched dataset refused

- **WHEN** features are built against data whose hash differs from
  the manifest
- **THEN** the build fails with an explicit error and writes nothing
