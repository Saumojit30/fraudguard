# FraudGuard — Project Context for OpenSpec

## Purpose

FraudGuard is a real-time credit-card fraud scoring service: server-side
point-in-time velocity features, calibrated fraud probabilities, and
amount-aware expected-cost APPROVE/REVIEW/BLOCK decisions under a
review-capacity cap, served by FastAPI with audit logging, drift
monitoring, and a stream-replay simulator. The full requirements,
design decisions, and rationale live in `PRD.md` (v2.0, 2026-12-23);
this file records only what OpenSpec work must obey. Where this file
and the PRD disagree, the PRD wins and this file gets fixed.

Status: Changes 1-4 (data/splits, point-in-time features,
training/calibration, cost policy + frozen test evaluation)
implemented, gates passed, archived 2026-12-23. Test verdict:
PR-AUC 0.9508, calibration gate PASS, policy cost $432/10k vs
$14,415 approve-all. Change 5 (scoring API) implemented and archived 2026-12-23
(local smoke p50 83 ms after covering-index fix). Change 6
(simulator and load test) proposal drafted, awaiting approval.
Every PRD number not yet measured by a change is a TARGET or an
assumption.

## Tech stack (planned, per PRD)

- Python 3.11+, FastAPI + Pydantic v2, Uvicorn
- LightGBM primary model; Logistic Regression baseline; rules baseline;
  SMOTE as ablation only (imblearn pipeline)
- scikit-learn pipelines for all fitted preprocessing; Platt/isotonic
  calibration on a dedicated split
- PostgreSQL (prod) / SQLite (local) via SQLAlchemy: transaction
  history, audit log, delayed chargeback labels
- Data: Sparkov simulated transactions (Kaggle, never committed,
  `data/raw/` gitignored) + seeded synthetic fixture with identical
  schema for CI/tests
- Docker (`python:3.11-slim`, non-root), Render deployment, GitHub
  Actions CI (ruff, pytest, docker build, fixture training smoke)

## Conventions for OpenSpec work

- One change per step, in the PRD §17 queue order. Proposal BEFORE
  code: every change gets `proposal.md`, `design.md`, `tasks.md`, and
  spec deltas under `openspec/changes/<name>/`, is implemented only
  after author approval, and is archived only when its tasks and gate
  are done. Validate before committing:
  `~/workspace/tools/openspec/node_modules/.bin/openspec validate --all`
  must pass.
- Every proposal carries a **threats-to-validity** section and states
  what is out of scope.
- Targets are labelled TARGET, assumptions labelled assumption; only
  measured results are reported as results, with the evidence (test
  output, report path, commit) named.
- Leakage discipline (PRD §5, §11) is not negotiable per change:
  chronological splits (train/tune/calibrate/policy/test), fitted
  statistics only on their designated split, point-in-time features
  with offline/online parity, label-availability lag for label-derived
  aggregates.
- The test split is touched once per frozen candidate. Re-runs are
  logged with reasons; test never selects between variants.
- No scope additions (Redis, Prometheus, XGBoost, sequence models,
  frontend) without a PRD amendment.
- Local-only git until the author decides otherwise; no remote, no
  push, dataset and artifacts never committed.
- Commit author: Saumojit30 <santrasaumojit05@gmail.com>.

## Change queue (PRD §17)

1. `data-ingestion-and-splits` — schema, synthetic fixture, Sparkov
   ingestion + hashing, 5-way chronological splits, leakage scaffolding
2. `point-in-time-features` — shared offline/online features, history store
3. `training-and-calibration` — rules/LogReg/LightGBM, SMOTE ablation, calibration
4. `cost-policy-and-evaluation` — expected-cost policy + caps, test report
5. `scoring-api` — FastAPI, auth, idempotency, degraded modes, audit
6. `simulator-and-load-test` — stream replay, latency report
7. `deployment-and-monitoring` — Docker, CI/CD, Render, drift, promotion gate
