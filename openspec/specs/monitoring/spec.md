# monitoring Specification

## Purpose
TBD - created by archiving change deployment-and-monitoring. Update Purpose after archive.

## Requirements

### Requirement: Drift PSI reporting
The service SHALL report Population Stability Index for the
fraud score and top features against a frozen training
reference, with warn above 0.1 and alarm above 0.2, the sample
size behind each value, and an explicit insufficient-data state
below 200 scored requests. The endpoint SHALL require
authentication.

#### Scenario: Fresh service drift query
- **WHEN** drift is queried before 200 requests are scored
- **THEN** the response states insufficient data instead of a
  PSI value

### Requirement: Shadow scoring isolation
When a challenger bundle is configured, each request SHALL also
be scored by the challenger and logged with its would-be
decision, while the response always comes from the champion.
Challenger failure SHALL NOT affect the response or readiness,
and divergence rate SHALL be exposed in metrics.

#### Scenario: Challenger crashes
- **WHEN** challenger scoring raises on a request
- **THEN** the champion response is returned normally and the
  shadow error counter increments

### Requirement: Card erasure
An authenticated request SHALL delete a card token's history,
decisions, and profile, returning deletion counts, without
affecting other cards. The append-only audit stream's retention
tension SHALL be documented.

#### Scenario: Erase one card
- **WHEN** erasure is requested for a card with history
- **THEN** its rows are gone from all stores and another card's
  rows remain
