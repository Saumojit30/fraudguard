# Change 7: deployment-and-monitoring

## Why I'm doing this now

The system works and I've measured it: frozen test PR-AUC
0.9508, calibration gate passed, 100% replay agreement,
20 req/s sustained locally with an honest P99 miss on shared
CPUs. What's missing is everything around the model that makes
it a system instead of a notebook result — a container, CI, a
deploy path, drift monitoring, a promotion gate with no manual
bypass, rollback I've actually rehearsed, and a README where
every number is one I measured. This is the last change in the
PRD queue; after it, the project is presentable as-is.

## What I'm building

- **Docker**: `python:3.11-slim`, non-root, prod requirements
  only, bundle + policy mounted (not baked — promotion must not
  require an image rebuild), healthcheck on `/health/ready`,
  `docker-compose.yml` for local runs.
- **CI**: GitHub Actions — ruff, full pytest on the synthetic
  fixture, docker build. No Kaggle data needed in CI.
- **Render config**: `render.yaml` (Docker web service, health
  check path, env vars documented, secrets marked `sync: false`).
  Actual deploy happens when I create the GitHub repo and push;
  the config lands now so that step is mechanical.
- **Drift monitoring**: PSI on score + top features against a
  training reference (quantile bins frozen in
  `artifacts/drift_reference.json`), served at
  `GET /v1/metrics/drift` (auth), warn > 0.1, alarm > 0.2.
  In-process ring buffer of recent scored feature vectors;
  labelled with sample size, never presented as more than it is.
- **Champion/challenger shadow scoring**: optional challenger
  bundle via env; when configured, every request is also scored
  by the challenger and logged to the audit stream — the
  response always comes from the champion. Divergence rate in
  metrics.
- **Promotion gate**: `scripts/promote.py` — the only path from
  candidate bundle to serving config. Checks checksums, ECE gate on the Policy split (held out from calibrator
  fitting), cost vs champion on the Policy protocol (never test),
  parity tests green; writes the version pointer only if all
  pass. No manual "just deploy this file" path.
- **Rollback rehearsal**: repoint version config to the previous
  bundle, restart, verify `/health/ready` + one scored
  transaction, timed and documented.
- **Card erasure**: `DELETE /v1/cards/{card_token}` (auth)
  deletes history + decisions + profile for a token, tested,
  with the audit-retention tension documented (PRD §15).
- **README**: product page — what it is, architecture diagram,
  measured results table (test PR-AUC, calibration, cost vs
  baselines with CI, latency with machine context and the P99
  miss stated), how to run, limitations section leading with
  on-Sparkov separability. Every number traceable to a report
  in `artifacts/` or a gate record in `openspec/`.

## Decisions I need from you

1. **Postgres now or later?** PRD §16 says Render + managed
   Postgres. This machine has no Docker and no Postgres, so a
   Postgres store written now cannot be verified here — it
   would ship untested, which breaks our rule. Options:
   (a) implement `PostgresHistoryStore` behind the protocol +
   compose service, verified only by CI service container once
   the repo is pushed — honest "implemented, CI-verified later"
   label; (b) ship SQLite-on-volume for v1 deployment, Postgres
   as a documented next step. I recommend (a): the protocol
   boundary already exists, CI can run a real Postgres, and
   "works on SQLite, Postgres adapter CI-tested" is a stronger
   interview answer than either alone — as long as we label
   verification state accurately until CI actually runs.
2. **GitHub repo + push in this change?** The repo is local-only.
   Creating `Saumojit30/fraudguard` and pushing needs a fresh
   token from you. I recommend: finish Change 7 locally, then
   push as the closing step so CI (including docker build and
   Postgres tests) actually runs and we report its verdict —
   that's the difference between "deploy-ready" and "deployed
   pipeline proven". Render deploy itself stays your account
   action; I'll hand you the exact steps.
3. **Bundle in git?** Model bundle is gitignored today. For
   Render, the bundle must reach the service somehow: baked
   into the image at build time from a release artifact, or
   mounted. I recommend: keep binaries out of git; Dockerfile
   accepts the bundle as a build-context directory
   (`artifacts/bundle` + `policy.json`) copied in when present,
   checksum-verified at startup either way; README documents
   how to produce it (`train_candidates.py` + `evaluate.py`).
   A clean clone can retrain the whole thing from the dataset
   script — that's the reproducibility story.

## What I'm not doing

- No Redis, Prometheus, or frontend (PRD scope rule).
- No live-traffic claims: drift/shadow run on whatever traffic
  exists; simulator replay stays labelled replay.
- No threshold tuning on test, ever — promotion gate uses the
  Policy protocol.

## Gate

- Full pytest + ruff + `openspec validate --all` green,
  including new tests: PSI math, drift endpoint, shadow scoring
  (response from champion, divergence logged), promotion gate
  pass/fail paths, erasure, Dockerfile static checks.
- Docker build verified where a Docker daemon exists (CI after
  push); if not verified locally, stated plainly.
- Rollback rehearsed locally with timings recorded.
- README numbers cross-checked against source reports before
  commit.
