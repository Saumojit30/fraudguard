# simulator Specification

## Purpose

Chronological stream replay through the real API for correctness
agreement, load latency, and delayed-label evaluation.
Source: PRD §12, §14.

## ADDED Requirements

### Requirement: Replay runs are isolated

Each simulator run SHALL start from a fresh copy of the seeded
history DB; appends from one run SHALL NOT affect another run
or the seed.

#### Scenario: Two consecutive runs

- **WHEN** the same replay runs twice
- **THEN** both runs see identical starting history and produce
  identical decisions in correctness mode

### Requirement: Correctness agreement with offline pipeline

Sequential replay decisions SHALL agree with the offline frozen
pipeline on at least 99% of rows; divergences SHALL be listed
with both probabilities.

#### Scenario: Skew detection

- **WHEN** correctness replay completes
- **THEN** the report states agreement rate and any divergent
  transaction ids

### Requirement: Latency reported client and server side

Load results SHALL report client-measured and server-reported
(`inference_ms`) P50/P95/P99 per rate, achieved vs target
throughput, and error counts, with machine context.

#### Scenario: Load report completeness

- **WHEN** the load report is written
- **THEN** every tested rate has percentiles, achieved rate,
  and the verdict against the 50 ms P99 @ 20 req/s target

### Requirement: Labels join only after maturation

Replay evaluation SHALL join labels only where decision time +
45 days has passed in simulated time, and SHALL label results
as replay performance, never live.

#### Scenario: Immature label excluded

- **WHEN** evaluation runs before a label's maturation time
- **THEN** that transaction is excluded from precision/recall
