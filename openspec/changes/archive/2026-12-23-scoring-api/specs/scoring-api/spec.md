# scoring-api Specification

## Purpose

Real-time scoring behind a trust boundary: authorization-time
facts in, server-computed features, calibrated probability,
cost-policy decision. Source: PRD §13.

## ADDED Requirements

### Requirement: Clients cannot supply features

The score request SHALL accept only authorization-time facts;
extra fields (including any client-computed velocity/history
feature) SHALL be rejected with 422. All history features are
computed server-side from the history store.

#### Scenario: Client-supplied velocity rejected

- **WHEN** a request includes a `velocity_count_1h` field
- **THEN** the response is 422 and nothing is scored or appended

### Requirement: Idempotent scoring

A repeated `transaction_id` with identical payload SHALL return
the stored decision verbatim without re-scoring or
double-appending history. The same id with a different payload
SHALL return 409.

#### Scenario: Replay

- **WHEN** the same score request is sent twice
- **THEN** both responses are identical and history contains one
  appended record

### Requirement: Unknown categories are scored, not rejected

An unseen `merchant_category` SHALL map to `__unknown__` and be
scored. Missing merchant coordinates SHALL produce NaN geo
features and still score.

#### Scenario: New category appears

- **WHEN** a transaction arrives with a category never seen in
  training
- **THEN** the response is 200 with a decision

### Requirement: Degraded history mode floors large decisions

If the history store is unavailable, scoring SHALL continue with
transaction-only features, set `degraded: true`, and floor the
decision at REVIEW for amount >= $200.

#### Scenario: History outage, large amount

- **WHEN** history lookup fails for a $500 transaction
- **THEN** the decision is REVIEW or BLOCK and `degraded` is true

### Requirement: Liveness independent of dependencies

`/health/live` SHALL succeed whenever the process runs;
`/health/ready` SHALL fail when the model bundle is missing/
corrupt or history is unreachable, and `/v1/score` SHALL return
503 until ready. No fallback model is ever served.

#### Scenario: Corrupt bundle at startup

- **WHEN** the bundle checksum does not verify
- **THEN** liveness passes, readiness fails, scoring returns 503
