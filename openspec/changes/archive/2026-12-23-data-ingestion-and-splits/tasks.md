# Tasks: data ingestion and chronological splits

Implementation starts only after author approval of this proposal.
Gate = proposal.md Acceptance gate. Check items off as verified, with
evidence (test counts, report values) noted next to the item.

## A. Scaffolding

- [x] A.1 `pyproject.toml` (package `fraudguard`, Python ≥ 3.11, ruff
      config), `requirements.txt` (pandas, numpy, pyarrow),
      `requirements-dev.txt` (pytest, ruff)
- [x] A.2 Package layout `src/fraudguard/data/` with `__init__.py`
      files; `tests/` with conftest providing fixture frames

## B. Schema and ingestion

- [x] B.1 `data/schema.py`: canonical columns/dtypes, `SchemaError`,
      `validate_raw(df)` and `validate_canonical(df)` collecting all
      violations
- [x] B.2 `data/ingest.py`: load + concat raw files, drop PII columns,
      HMAC `cc_num` → `card_token` (refuse dev secret for raw data),
      derive `channel`, UTC timestamps, sorted parquet output,
      `IngestionReport` with hashes/counts/fraud rate/date range
- [x] B.3 `scripts/download_data.py`: mirror download (Kaggle CLI if
      configured) + mandatory SHA-256 verification against canonical
      hashes; no credential handling
- [x] B.4 `data/README.md`: provenance, CC0 license, verified hashes
      and measured facts (done 2026-12-23, pre-implementation)

## C. Synthetic fixture

- [x] C.1 `data/synthetic.py`: seeded generator, canonical mode +
      `raw=True` Sparkov-shaped mode, planted fraud episodes
      (velocity/night/online/high-amount/new-merchant/far-geo),
      tunable prevalence
- [x] C.2 Determinism: same seed → identical frame hash; different
      seed → different data, same schema

## D. Splits

- [x] D.1 `data/splits.py`: chronological 50/15/10/10/15 assignment,
      timestamp-tie handling at cuts, ordering assertions,
      `SplitManifest` JSON (fractions, cuts, per-split row/fraud
      counts, dataset hash, git SHA)

## E. Tests

- [x] E.1 Schema tests: valid frame passes; each violation class
      (missing column, bad amount, bad label, duplicate
      transaction_id, out-of-range coords) rejected with all
      violations listed
- [x] E.2 Ingestion tests on raw-mode fixture: PII columns absent from
      output, `card_token` stable per card and secret-dependent, dev
      secret refused for raw path, channel derivation incl. `unknown`
- [x] E.3 Split tests: fractions within rounding, strict timestamp
      ordering, tie-at-cut adjustment, manifest completeness
- [x] E.4 Leakage scaffolding: future-invariance of ingestion + split
      assignment under appended future rows
- [x] E.5 Fixture determinism + prevalence within tolerance of target

## F. Verification and closing

- [x] F.1 `pytest` green, `ruff check .` clean,
      `openspec validate --all` passes — outputs recorded
- [x] F.2 Real-data verification: files already in `data/raw/`
      (checksum-verified 2026-12-23); ingestion run through the new
      pipeline; report matches `data/README.md` measured facts
- [x] F.3 Commit with receipts (test counts, manifest summary);
      report gate result to author before proposing Change 2

## Gate evidence (2026-12-23)

- pytest: **27 passed** (schema, ingest, splits, leakage scaffolding,
  synthetic determinism/signals). ruff: clean. openspec validate: 1/1.
- Real-data ingestion: 1,852,394 rows in/out, 9,651 fraud (0.521%),
  999 distinct cards, 693 merchants, 2019-01-01 → 2020-12-31,
  checksums match canonical Kaggle hashes, ingest 35.8s, parquet
  113 MB. Matches `data/README.md` measured facts exactly.
- Split manifest (data/processed/split_manifest.json): train 926,197
  (5,223 fraud) / tune 277,859 (1,735) / calibrate 185,240 (933) /
  policy 185,239 (836) / test 277,859 (924); cuts 2020-01-02 /
  2020-05-18 / 2020-07-23 / 2020-10-03; tie adjustments 0.
- Finding during verification: channel is `unknown` for 59% of rows
  (only grocery/misc/shopping carry _net/_pos suffixes). PRD amended:
  channel derived server-side from category in training and serving
  alike; fixture categories aligned to the real Sparkov 14.
- HMAC secret generated into gitignored `.env` (chmod 600) so card
  tokens stay consistent across changes; never committed.
- Change NOT archived yet, pending author review of this gate.
