# Design: data ingestion and chronological splits

Source: PRD §4 (dataset), §5 (splits), §11 (leakage tests), §15
(security/privacy). This design records the decisions the proposal
left open and the exact contracts later changes build on.

## Canonical schema (post-ingestion)

One row per transaction, sorted by `timestamp`:

| Column | Type | Notes |
|---|---|---|
| `transaction_id` | str | from `trans_num`; unique, asserted |
| `card_token` | str | `ct_` + HMAC-SHA256(cc_num, secret) hex[:32]; raw cc_num dropped |
| `timestamp` | datetime64[ns, UTC] | from `trans_date_trans_time` |
| `amount` | float64 | > 0, asserted; currency USD (dataset-implicit, recorded) |
| `merchant_id` | str | hashed merchant name, stable across runs |
| `merchant_category` | str | raw category, e.g. `shopping_net` |
| `channel` | str | `online` if category endswith `_net`, `pos` if `_pos`, else `unknown` (counted and reported, never silently dropped) |
| `card_lat`, `card_long` | float64 | cardholder home coords; feature input only, not persisted to audit later |
| `merch_lat`, `merch_long` | float64 | merchant coords |
| `is_fraud` | int8 | 0/1 target |

Dropped at ingestion, never written to processed data: `first`, `last`,
`street`, `dob`, `gender`, `job`, `city`, `state`, `zip`, `city_pop`,
raw `cc_num`, row index. A test asserts none of these columns exist in
the processed frame.

## Validation approach

Explicit validation code in `schema.py` (no pandera dependency in v1):
required columns present, dtypes coercible, `amount > 0`,
`is_fraud ∈ {0,1}`, timestamps parseable and within a sane range,
coordinates in range, `transaction_id` unique, no nulls in required
columns. Failures raise `SchemaError` listing every violation found
(not just the first), because a data file that fails one check usually
fails several and the author should see all of them in one run.
Rationale: one less dependency, and the checks are few and stable.
Revisit if schema churn appears.

## Ingestion contract

`ingest(raw_dir, out_dir, secret) -> IngestionReport`:

- Reads `fraudTrain.csv` + `fraudTest.csv`, concatenates, sorts by
  timestamp. The Kaggle-provided split is **not** preserved; §5 splits
  are ours.
- Refuses the fixture/dev HMAC secret for raw ingestion (secret must
  come from `FRAUDGUARD_HMAC_SECRET` env and differ from the dev
  constant).
- Writes `data/processed/transactions.parquet` (gitignored) and
  returns a report: per-file SHA-256, row counts in/out, fraud rate,
  date range, distinct cards/merchants, channel counts incl.
  `unknown`, dropped-column list. The report is what fills
  `data/README.md` — measured, not copied from the PRD.
- Idempotent: re-running on the same files produces byte-identical
  parquet (sorted, fixed dtypes) and the same report.

## Synthetic fixture

`make_fixture(seed=42, n_cards=50, n_merchants=40, n_days=180) ->
DataFrame` in the canonical schema directly (post-ingestion shape, so
downstream code cannot tell fixture from real):

- Each card: home coords, spending profile (typical amount lognormal,
  active hours, preferred categories).
- Legit transactions: Poisson-ish arrivals, amounts near profile,
  merchants near home, mostly daytime.
- Fraud episodes: a card is compromised; burst of online, night-time,
  high-amount, far-from-home, new-merchant transactions over hours.
  This plants exactly the velocity/amount/novelty/geo signals PRD §6
  features target, so Change 2/3 smoke tests have signal to find.
- Prevalence tunable, default ~0.5%. Deterministic per seed: same seed
  → identical frame (hash asserted in tests).
- Size default ~20–40k rows: big enough for split fractions to be
  meaningful, small enough for CI in seconds.

The fixture is a code-path and leakage-property testbed. It is never
used for model-quality claims (proposal, threats to validity).

## Splits

`assign_splits(df, fractions=(0.50, 0.15, 0.10, 0.10, 0.15)) ->
(df_with_split, SplitManifest)`:

- Sort by timestamp (stable tie-break: `transaction_id`), assign by
  cumulative row fraction. Cut timestamps recorded in the manifest.
- Assert: fractions sum to 1; every split non-empty; max timestamp of
  each split < min timestamp of the next — with one documented edge:
  identical timestamps straddling a cut. Ties at a cut are moved
  entirely into the earlier split so the strict inequality holds;
  the manifest records the adjustment count.
- Manifest JSON: fractions, cut timestamps, row/fraud counts per
  split, dataset hash, code git SHA, created-at. Later changes refuse
  to train against a manifest whose dataset hash does not match the
  processed data.

## Leakage scaffolding (this change's share of PRD §11)

- Split ordering test (above).
- Future-invariance scaffold: ingest + split a fixture; append extra
  future rows; re-run; assert every original row's ingested values and
  split assignment are unchanged. (Feature-level future-invariance
  arrives in Change 2, where features exist.)
- Fit-scope scaffolding: `SplitManifest` is the object later changes
  check fitted-statistic provenance against; no fitting exists yet.

## Dependencies introduced

Runtime: `pandas`, `numpy`, `pyarrow` (parquet). Dev: `pytest`,
`ruff`. Everything else (sklearn, lightgbm, fastapi) arrives with the
change that needs it — the dependency list grows by justification,
not by template.

## Alternatives considered

- **Use Kaggle's provided train/test split:** rejected — we need five
  splits with calibration/policy separation, and inheriting a split
  we didn't verify is how leakage sneaks in.
- **Stratified random splits:** rejected — destroys the chronological
  realism the whole design depends on; prevalence drift over time is
  a feature of the problem, not noise to shuffle away.
- **Pandera for schema validation:** deferred, see Validation above.
- **Generating the fixture in raw Sparkov shape** (with PII columns)
  so ingestion itself is fixture-tested: partially adopted — the
  fixture generator has a `raw=True` mode emitting Sparkov-shaped
  columns (fake names etc.) so `ingest()` is tested end-to-end in CI
  without Kaggle. Canonical mode is the default for downstream tests.
