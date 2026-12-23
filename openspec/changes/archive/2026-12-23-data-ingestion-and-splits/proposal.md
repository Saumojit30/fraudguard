# Data ingestion and chronological splits — the foundation everything else stands on

## Why

PRD §4–§5, §11. Every later claim (features, calibration, cost policy,
savings) is only as honest as the data layer under it. The v1 draft's
weaknesses start here: an undecided dataset ("Dataset 2026 or
Sparkov"), a single validation split reused for tuning and thresholds,
and no test that leakage is actually absent. This change builds the
data foundation with those defects designed out:

- **One dataset, decided:** Sparkov simulated transactions (card
  identity + timestamps + ~0.5% prevalence), ingested with schema
  validation, PII dropped at the boundary, `cc_num` HMAC-hashed to
  `card_token` and never persisted raw.
- **Five chronological splits** (train/tune/calibrate/policy/test)
  instead of three, so calibration and policy derivation each get
  their own data and test stays untouched.
- **A seeded synthetic fixture** with the identical schema, so CI,
  leakage tests, and a reviewer's fresh clone never need Kaggle.
- **Leakage test scaffolding** from day one: split ordering and
  future-invariance tests that later changes extend.

Nothing in this change trains a model. Its output is trustworthy,
versioned, split data plus the tests that prove the splits are clean.

## What Changes

- `src/fraudguard/data/schema.py` — canonical schema (columns, dtypes,
  ranges, category/channel vocabularies), pandera-style validation
  (pandera if it installs cleanly, else explicit checks — decided in
  design.md), column disposition per PRD §4.4.
- `src/fraudguard/data/ingest.py` — load `fraudTrain.csv` +
  `fraudTest.csv` from `data/raw/`, validate, drop PII, hash
  `cc_num` → `card_token`, normalize timestamps to UTC, derive
  `channel`, write processed parquet + `data/README.md` facts (row
  counts, fraud rate, date range, SHA-256 of source files).
- `src/fraudguard/data/synthetic.py` — seeded fixture generator:
  ~50 cards, ~40 merchants, planted velocity/amount/night-online fraud
  patterns, identical output schema, deterministic per seed.
- `src/fraudguard/data/splits.py` — chronological 50/15/10/10/15
  split assignment with recorded cut timestamps and ordering
  assertions; split manifest written as JSON.
- `scripts/download_data.py` — documents the manual Kaggle step,
  verifies presence/schema/hashes after placement. Downloads nothing
  itself without author credentials.
- `tests/test_data_schema.py`, `tests/test_splits.py`,
  `tests/test_leakage_scaffolding.py` — schema rejection cases,
  split ordering/fractions, future-invariance scaffold (appending
  future rows does not change earlier rows' split assignment or
  ingested values).
- `data/README.md` — provenance, license check result, hashes,
  verified dataset facts (filled at real-data verification; until
  then explicitly marked UNVERIFIED).
- Project scaffolding: `pyproject.toml`, `requirements.txt`,
  `requirements-dev.txt`, package `__init__` files, ruff config.

## Out of scope

- Feature engineering (Change 2), any model training (Change 3),
  EDA notebook (can be drafted alongside but is not this change's
  gate), history-store DB schema (Change 2), API (Change 5).
- Downloading Sparkov automatically or committing any data file.
- Deciding the merchant fraud-rate feature (PRD §5: default off,
  decided in Change 3 under the label-lag rule).

## Threats to validity

- **Dataset facts in the PRD are unverified** (row counts, prevalence,
  date range are from public descriptions). This change's closing
  step verifies them against the actual files; if reality differs
  materially (e.g. prevalence, card count), the PRD gets amended
  before Change 2, not after results exist.
- **Synthetic fixture ≠ Sparkov.** Fixture tests prove code paths and
  leakage properties, never model quality. Any number produced on the
  fixture is labelled as such.
- **Dataset access: resolved 2026-12-23.** The CC0 files were
  downloaded from a public mirror and SHA-256-verified against the
  canonical Kaggle hashes (see `data/README.md`); they are present in
  `data/raw/`. A first mirror tried was Excel-truncated with
  precision-destroyed card numbers and was rejected — checksum
  verification is therefore part of the download script, not optional.
- **HMAC secret handling:** ingestion needs the secret from env; a
  default dev secret is used for the fixture only and must never hash
  real card numbers. Enforced by refusing the dev secret when
  ingesting from `data/raw/`.

## Acceptance gate

1. `pytest` green: schema, splits, leakage scaffolding, fixture
   determinism (same seed → identical frame hash).
2. `ruff check .` clean.
3. `openspec validate --all` passes.
4. Split manifest on the fixture shows strictly increasing cut
   timestamps and target fractions within rounding.
5. Real-data verification (closing step): Sparkov files (already
   downloaded + checksum-verified 2026-12-23, facts in
   `data/README.md`) ingested through the new pipeline; ingestion
   report matches the recorded facts.
