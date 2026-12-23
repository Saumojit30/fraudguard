# calibration Specification

## Purpose

Calibrate the primary candidate's probabilities on the Calibrate
split so the Change 4 cost policy multiplies honest probabilities
by money. Source: PRD §8.

## ADDED Requirements

### Requirement: Calibrator selection is out-of-fold honest

Platt vs. isotonic SHALL be selected by cross-validated
out-of-fold Brier score inside the Calibrate split, not by score
on rows the calibrator was fit on. The winner SHALL then be refit
on the full Calibrate split.

#### Scenario: Selection audit

- **WHEN** calibration completes
- **THEN** the run record shows OOF Brier/ECE for both calibrators
  and the selection follows the lower OOF Brier

### Requirement: Calibration quality is reported with bin counts

Reports SHALL include Brier and ECE before vs. after calibration,
reliability bins with per-bin counts, and a decision-range
(p in [0.001, 0.5]) view. No test-split calibration claim is made
in this change; the PRD §8 test-ECE gate belongs to Change 4.

#### Scenario: Reliability report

- **WHEN** the calibration report is produced
- **THEN** every bin shows count, mean predicted probability, and
  observed fraud rate

### Requirement: Artifact bundle is checksum-verified

The candidate bundle (model, calibrator, metadata) SHALL carry
SHA-256 checksums and the feature schema version; loading SHALL
refuse on checksum mismatch or schema-version mismatch.

#### Scenario: Corrupted artifact refused

- **WHEN** a bundle file is modified after saving
- **THEN** load fails with an explicit checksum error
