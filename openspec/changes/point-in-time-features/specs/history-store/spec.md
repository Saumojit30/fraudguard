# history-store Specification

## Purpose

Persist scored/seeded transactions and answer strictly-prior
history queries for online feature computation. Source: PRD §6.4,
§13.1. SQLite implementation now; Postgres later behind the same
interface.

## ADDED Requirements

### Requirement: Append-after-decision with idempotency

The store SHALL append a transaction after its decision and SHALL
treat a repeated `transaction_id` append as a no-op returning
False, never double-counting history.

#### Scenario: Duplicate append

- **WHEN** the same `transaction_id` is appended twice
- **THEN** the second append returns False and history contains the
  transaction once

### Requirement: Prior-history queries are strictly before

Prior-window and summary queries SHALL return only transactions
with timestamp strictly before the query timestamp for that card.

#### Scenario: Same-timestamp exclusion in store queries

- **WHEN** history is queried at timestamp T for a card with a
  transaction at exactly T
- **THEN** that transaction is absent from prior rows and summary
  aggregates

### Requirement: Card summary covers all-history aggregates

The summary SHALL provide history depth, first-seen timestamp,
previous transaction (timestamp and merchant coordinates), prior
amount median/mean/std inputs, and seen merchant/category sets —
computed over all strictly-prior rows, not only the recent window.

#### Scenario: Novelty beyond the window

- **WHEN** a card reuses a merchant last used 60 days ago
- **THEN** the summary reports the merchant as seen (novelty 0)
  even though it is outside the 30-day prior window
