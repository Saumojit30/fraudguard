# deployment Specification

## Purpose
TBD - created by archiving change deployment-and-monitoring. Update Purpose after archive.

## Requirements

### Requirement: Containerized service
The scoring service SHALL run from a slim Docker image as a
non-root user with production dependencies only, one worker by
default, and a healthcheck against the readiness endpoint. The
model bundle and policy SHALL be checksum-verified at startup
whether baked into the image or mounted.

#### Scenario: Image without bundle
- **WHEN** the container starts without a model bundle
- **THEN** liveness passes, readiness returns 503, and scoring
  returns 503 with no fallback model

### Requirement: CI gate
Every push SHALL run lint, the full test suite on the synthetic
fixture, store tests against a real Postgres service container,
and a Docker image build. CI SHALL NOT require the Sparkov
dataset or any secret.

#### Scenario: Clean clone CI
- **WHEN** CI runs on a fresh clone with no data or artifacts
- **THEN** all jobs pass using only committed code and fixtures

### Requirement: Promotion only through the gate
A candidate bundle SHALL become the serving bundle only through
the promotion gate, which verifies checksums, calibration ECE,
and policy-split expected cost non-inferiority with caps
holding. A failed gate SHALL leave the serving pointer
untouched. There SHALL be no manual deploy path bypassing the
gate.

#### Scenario: Candidate fails ECE gate
- **WHEN** promotion is attempted with ECE above the gate
- **THEN** the command exits non-zero and the serving pointer
  still names the previous bundle

### Requirement: Rollback by pointer
Rollback SHALL consist of repointing the serving config to the
previous bundle and restarting, and SHALL be rehearsed with
timings recorded before the system is called deployable.

#### Scenario: Rollback rehearsal
- **WHEN** the pointer is reverted and the service restarted
- **THEN** readiness passes and scored responses carry the
  previous model version
