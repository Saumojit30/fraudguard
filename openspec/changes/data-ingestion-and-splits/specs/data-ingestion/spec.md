# data-ingestion Specification

## Purpose

Ingest Sparkov raw files (or the raw-mode synthetic fixture) into a
canonical, PII-free, schema-validated transaction table with measured
provenance. Source: PRD §4, §15.

## ADDED Requirements

### Requirement: Canonical schema validation

The system SHALL validate raw input against the Sparkov schema and
canonical output against the canonical schema (design.md), collecting
all violations into one `SchemaError` rather than failing on the
first.

#### Scenario: Valid raw files ingest cleanly

- **WHEN** `fraudTrain.csv` and `fraudTest.csv` with the expected
  columns are ingested
- **THEN** a canonical frame sorted by timestamp is produced and an
  ingestion report records per-file SHA-256, row counts, fraud rate,
  and date range

#### Scenario: Invalid data is rejected with all violations listed

- **WHEN** input contains a non-positive amount, a label outside
  {0,1}, and a duplicate `transaction_id`
- **THEN** ingestion raises `SchemaError` naming all three violation
  classes and writes no processed output

### Requirement: PII dropped and card identity hashed at the boundary

The system SHALL drop name, street, dob, gender, job, city, state,
zip, and city_pop columns during ingestion, SHALL replace `cc_num`
with an HMAC-SHA256 `card_token`, and SHALL never persist the raw card
number.

#### Scenario: Processed data contains no PII

- **WHEN** ingestion completes
- **THEN** none of the dropped columns exist in the processed frame
  and `card_token` values carry the `ct_` prefix

#### Scenario: Dev secret refused for real data

- **WHEN** ingestion of files from `data/raw/` is attempted with the
  fixture/dev HMAC secret or no secret configured
- **THEN** ingestion refuses with an explicit error before reading
  card numbers

### Requirement: Channel derivation is explicit

The system SHALL derive `channel` from the merchant category suffix
(`_net` → online, `_pos` → pos) and SHALL count categories matching
neither as `unknown` in the ingestion report rather than dropping or
guessing.

#### Scenario: Unrecognized category suffix

- **WHEN** a category has neither `_net` nor `_pos` suffix
- **THEN** its channel is `unknown` and the report's unknown count
  includes it

### Requirement: Synthetic fixture mirrors the schema deterministically

The system SHALL provide a seeded fixture generator emitting the
canonical schema (and a raw Sparkov-shaped mode for ingestion tests)
with planted velocity/night/online/high-amount fraud patterns.

#### Scenario: Same seed, same fixture

- **WHEN** the fixture is generated twice with the same seed
- **THEN** the two frames are identical by hash

#### Scenario: Fixture prevalence near target

- **WHEN** the fixture is generated with default settings
- **THEN** its fraud rate is within tolerance of the configured
  target (~0.5%)
