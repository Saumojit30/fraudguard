# Tasks: deployment-and-monitoring

## A. Container and CI

- [x] A.1 requirements-prod.txt (serving deps only)
- [x] A.2 Dockerfile (slim, non-root, healthcheck, optional
      bundle copy) + .dockerignore
- [x] A.3 docker-compose.yml (api + postgres, env, volumes)
- [x] A.4 render.yaml (Docker service, health path, env vars,
      secrets sync:false)
- [x] A.5 .github/workflows/ci.yml (ruff, pytest, Postgres
      service tests, docker build)

## B. Postgres store

- [x] B.1 PostgresHistoryStore + PostgresApiStore behind
      existing interfaces, selected by DATABASE_URL
- [x] B.2 Store test suite parametrized over SQLite/Postgres
      (Postgres skipped without test URL; CI provides it)

## C. Monitoring

- [x] C.1 Drift reference builder script + frozen JSON
- [x] C.2 PSI computation + ring buffer + /v1/metrics/drift
- [x] C.3 Shadow scoring (challenger env, audit fields,
      divergence metrics, failure isolation)
- [x] C.4 Tests: PSI math, drift endpoint bands/insufficient
      data, shadow response-from-champion + divergence

## D. Promotion and rollback

- [x] D.1 promotion.py gate (checksums, ECE, policy cost
      non-inferiority, caps) + scripts/promote.py pointer write
- [x] D.2 make_app reads serving pointer; prev pointer kept
- [x] D.3 Tests: gate pass + each failure leaves pointer
      untouched
- [x] D.4 Rollback rehearsal locally, timings recorded

## E. Erasure

- [x] E.1 decisions.card_token column (migration-safe)
- [x] E.2 DELETE /v1/cards/{card_token} + counts + auth
- [x] E.3 Test: erasure removes history/decisions/profile,
      other cards untouched

## F. README and gate

- [x] F.1 README product page, numbers cross-checked vs
      reports
- [x] F.2 Full pytest + ruff + openspec validate --all
- [x] F.3 Docker build verification where daemon exists;
      otherwise stated unverified pending CI
- [x] F.4 Commit with receipts; report gate; PRD queue complete

## Gate evidence (2026-12-23)

- pytest: **71 passed, 1 skipped** (Postgres parity test skips
  locally, runs in CI service container), ruff clean,
  openspec validate 11/11. 7 new deployment tests: PSI
  hand-computed, drift insufficient/alarm, shadow scoring
  (champion governs, divergence 0.0 same-model), broken
  challenger isolation, erasure counts + other-card isolation,
  promotion pass/rollback, tampered-bundle rejection with
  pointer untouched, cap-violation rejection.
- Drift reference frozen from 50,000 Train rows
  (artifacts/drift_reference.json, bundle run_id + dataset
  hash recorded).
- Promotion gate run for real: candidate = champion bundle,
  checksums verified, **Policy-split ECE 0.000196** (gate
  0.02), policy cost $632.81/10k, rates review 0.35% /
  block 0.42% within caps, PROMOTED, serving.json written.
  Caught during this run: ECE on Calibrate is in-sample for
  the isotonic calibrator (~1e-19, meaningless) — gate moved
  to Policy split, design/proposal amended.
- Rollback rehearsal: server ready in 2.9s via serving
  pointer, scored REVIEW with correct model_version; rollback
  command 2.1s; restart ready in 3.3s, scored again; drift
  endpoint correctly insufficient_data at 1 sample. Both
  pointers named the same bundle (promoted twice), so this
  rehearses mechanics + timing, not a version change.
- Docker build NOT verified locally (no Docker daemon on this
  machine). CI docker job builds the image and asserts
  liveness 200 / readiness 503 without a bundle; verdict
  pending GitHub push. Postgres store likewise CI-verified
  only, labelled as such in README and code.
- README numbers cross-checked against evaluation_report.md
  and load_test_report.md before commit.
