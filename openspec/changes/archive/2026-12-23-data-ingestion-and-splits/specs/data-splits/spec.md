# data-splits Specification

## Purpose

Assign every transaction to exactly one of five chronological splits
(train/tune/calibrate/policy/test) with a recorded manifest, so that
calibration, policy derivation, and final evaluation each consume
data the earlier stages never fitted on. Source: PRD §5, §11.

## ADDED Requirements

### Requirement: Five chronological splits with strict ordering

The system SHALL assign splits by timestamp at fractions
50/15/10/10/15 (train/tune/calibrate/policy/test) such that the
maximum timestamp of each split is strictly less than the minimum
timestamp of the next.

#### Scenario: Split assignment respects fractions and order

- **WHEN** splits are assigned on the fixture
- **THEN** per-split row fractions match targets within rounding and
  cut timestamps are strictly increasing

#### Scenario: Timestamp ties at a cut

- **WHEN** identical timestamps straddle a split boundary
- **THEN** all tied rows move into the earlier split, strict ordering
  still holds, and the manifest records the adjustment count

### Requirement: Split manifest records provenance

The system SHALL write a split manifest JSON recording fractions, cut
timestamps, per-split row and fraud counts, dataset hash, and code
git SHA.

#### Scenario: Manifest matches the data it describes

- **WHEN** a manifest is produced for a processed dataset
- **THEN** its dataset hash equals the hash of that dataset and its
  per-split counts sum to the dataset row count

### Requirement: Future rows cannot change past assignments

Appending transactions with later timestamps SHALL NOT change the
ingested values of earlier transactions, and SHALL NOT change their
split assignment when splits are applied from the frozen manifest's
cut timestamps. (Re-deriving fraction boundaries on a grown dataset
would move them; freezing the manifest is what prevents that, and is
how manifests are reused in practice.)

#### Scenario: Future-invariance

- **WHEN** extra future-dated rows are appended, ingestion is re-run,
  and splits are applied from the original manifest
- **THEN** every original row keeps its values and its split, and the
  future rows land in the test split
