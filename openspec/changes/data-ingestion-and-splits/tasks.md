# Tasks: data ingestion and chronological splits

Implementation starts only after author approval of this proposal.
Gate = proposal.md Acceptance gate. Check items off as verified, with
evidence (test counts, report values) noted next to the item.

## A. Scaffolding

- [ ] A.1 `pyproject.toml` (package `fraudguard`, Python ≥ 3.11, ruff
      config), `requirements.txt` (pandas, numpy, pyarrow),
      `requirements-dev.txt` (pytest, ruff)
- [ ] A.2 Package layout `src/fraudguard/data/` with `__init__.py`
      files; `tests/` with conftest providing fixture frames

## B. Schema and ingestion

- [ ] B.1 `data/schema.py`: canonical columns/dtypes, `SchemaError`,
      `validate_raw(df)` and `validate_canonical(df)` collecting all
      violations
- [ ] B.2 `data/ingest.py`: load + concat raw files, drop PII columns,
      HMAC `cc_num` → `card_token` (refuse dev secret for raw data),
      derive `channel`, UTC timestamps, sorted parquet output,
      `IngestionReport` with hashes/counts/fraud rate/date range
- [ ] B.3 `scripts/download_data.py`: manual-Kaggle instructions +
      presence/schema/hash verification; no credential handling
- [ ] B.4 `data/README.md`: provenance + license placeholder marked
      UNVERIFIED until real-data verification

## C. Synthetic fixture

- [ ] C.1 `data/synthetic.py`: seeded generator, canonical mode +
      `raw=True` Sparkov-shaped mode, planted fraud episodes
      (velocity/night/online/high-amount/new-merchant/far-geo),
      tunable prevalence
- [ ] C.2 Determinism: same seed → identical frame hash; different
      seed → different data, same schema

## D. Splits

- [ ] D.1 `data/splits.py`: chronological 50/15/10/10/15 assignment,
      timestamp-tie handling at cuts, ordering assertions,
      `SplitManifest` JSON (fractions, cuts, per-split row/fraud
      counts, dataset hash, git SHA)

## E. Tests

- [ ] E.1 Schema tests: valid frame passes; each violation class
      (missing column, bad amount, bad label, duplicate
      transaction_id, out-of-range coords) rejected with all
      violations listed
- [ ] E.2 Ingestion tests on raw-mode fixture: PII columns absent from
      output, `card_token` stable per card and secret-dependent, dev
      secret refused for raw path, channel derivation incl. `unknown`
- [ ] E.3 Split tests: fractions within rounding, strict timestamp
      ordering, tie-at-cut adjustment, manifest completeness
- [ ] E.4 Leakage scaffolding: future-invariance of ingestion + split
      assignment under appended future rows
- [ ] E.5 Fixture determinism + prevalence within tolerance of target

## F. Verification and closing

- [ ] F.1 `pytest` green, `ruff check .` clean,
      `openspec validate --all` passes — outputs recorded
- [ ] F.2 Real-data verification: author places Sparkov files in
      `data/raw/`; ingestion run; measured facts + hashes + license
      written to `data/README.md`; PRD §4.1 figures confirmed or PRD
      amended. (Or explicit author deferral recorded in proposal.md.)
- [ ] F.3 Commit with receipts (test counts, manifest summary);
      report gate result to author before proposing Change 2
