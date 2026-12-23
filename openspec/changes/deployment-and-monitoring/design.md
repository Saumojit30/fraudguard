# Design: deployment-and-monitoring

## Docker

- Base `python:3.11-slim`, non-root `app` user, `WORKDIR /app`.
- `requirements-prod.txt`: fastapi, uvicorn, pydantic, pandas,
  numpy, scikit-learn, lightgbm, joblib, pyarrow, psycopg
  (pinned to tested major ranges). No pytest/ruff/imbalanced-
  learn in the serving image.
- Copy `src/`, run `uvicorn fraudguard.api.app:make_app
  --factory --workers 1` (1 worker measured best, Change 6).
- Bundle/policy: `COPY artifacts/bundle artifacts/policy.json`
  guarded by `.dockerignore` exceptions — build succeeds
  without them (service starts, readiness 503, documented),
  succeeds with them for real deploys. Checksum verification
  at startup already exists (Change 5).
- `HEALTHCHECK` hits `/health/ready` via python urllib (no curl
  in slim image).
- `docker-compose.yml`: api + postgres:16 service, volume for
  SQLite fallback, env file. Compose is the local rehearsal
  for Render topology.

## Postgres store

- `PostgresHistoryStore` + `PostgresApiStore` behind the same
  interfaces, selected by `FRAUDGUARD_DATABASE_URL` presence;
  SQLite remains default when unset.
- Same schema, `timestamptz` instead of ISO strings,
  `INSERT ... ON CONFLICT DO NOTHING` for idempotency,
  covering index equivalent. Summary aggregates translated
  (percentile_cont for median — note: linear interpolation vs
  SQLite offset median; parity tolerance documented, feature
  semantics unchanged within tolerance).
- Verification: CI service container runs the store test suite
  against real Postgres (`FRAUDGUARD_TEST_DATABASE_URL`).
  Locally untested until CI runs — labelled as such.

## Drift

- `scripts/build_drift_reference.py`: quantile bins (10) +
  expected proportions for score and top features
  (log_amount, velocity_sum_24h, amount_ratio_to_prior_median,
  geo_velocity_kmh, merchant_category proportions) from Train
  split features + champion scores. Frozen JSON with dataset
  hash + bundle run_id.
- API keeps a bounded ring buffer (last 5,000 scored feature
  vectors + scores) in-process; `GET /v1/metrics/drift`
  computes PSI per feature vs reference, returns value, band
  (stable/warn/alarm), sample size. Below 200 samples returns
  `insufficient_data` rather than a noisy PSI.
- PSI: sum((a-e) * ln(a/e)) with epsilon smoothing; unit-tested
  against hand-computed values.

## Shadow scoring

- `FRAUDGUARD_CHALLENGER_BUNDLE_DIR` optional. When set and
  checksum-valid, challenger scores each request after the
  champion decision; audit event gains challenger probability +
  would-be decision; metrics expose shadow count + divergence
  rate. Challenger failure never affects the response
  (exception swallowed, counter incremented).
- Invalid challenger bundle: service still ready (champion
  governs readiness), shadow disabled, metrics flag it.

## Promotion gate

- `scripts/promote.py --candidate <bundle> --policy <policy.json>`:
  1. checksum + schema verification of candidate bundle;
  2. ECE on Policy split ≤ 0.02 (Calibrate ECE is in-sample
     for the calibrator and meaningless);
  3. expected cost on Policy split ≤ champion cost × 1.02
     (non-inferiority margin) with caps holding;
  4. writes `artifacts/serving.json` pointer (bundle dir,
     policy path, promoted_at, gate report) only on full pass;
     any failure exits non-zero, pointer untouched.
- `make_app` reads `FRAUDGUARD_SERVING_POINTER` if set.
- Gate logic in `src/fraudguard/promotion.py`, unit-tested with
  fixture bundles (pass + each failure mode).

## Rollback

- Previous pointer retained as `serving.prev.json` on promote.
- Rehearsal: promote current bundle, score, rollback pointer,
  restart process, verify readiness + score + version fields,
  record wall times in tasks gate evidence.

## Erasure

- `DELETE /v1/cards/{card_token}` (API key): deletes from
  transaction_history, decisions (by stored card token —
  decisions table gains card_token column, migration-safe
  `ALTER TABLE ... ADD COLUMN` if missing), card_profiles.
  Returns counts deleted. Audit JSONL is append-only and NOT
  rewritten; README documents the tension and that audit
  events carry tokens only, no PII.

## CI

- `.github/workflows/ci.yml`: python 3.11, pip cache, ruff,
  pytest (fixture only), Postgres service container for store
  tests, docker build job. Training smoke on synthetic fixture
  included via existing tests.

## README

- Structure: pitch, architecture (Mermaid), measured results,
  decision policy explanation, how to run (local, compose,
  retrain from scratch), API summary, monitoring/promotion,
  limitations (Sparkov separability first), repo map.
- Numbers only from: evaluation_report, load_test_report,
  gate records. Latency stated with machine context + P99 miss.
