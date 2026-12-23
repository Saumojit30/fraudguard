# Tasks: deployment-and-monitoring

## A. Container and CI

- [ ] A.1 requirements-prod.txt (serving deps only)
- [ ] A.2 Dockerfile (slim, non-root, healthcheck, optional
      bundle copy) + .dockerignore
- [ ] A.3 docker-compose.yml (api + postgres, env, volumes)
- [ ] A.4 render.yaml (Docker service, health path, env vars,
      secrets sync:false)
- [ ] A.5 .github/workflows/ci.yml (ruff, pytest, Postgres
      service tests, docker build)

## B. Postgres store

- [ ] B.1 PostgresHistoryStore + PostgresApiStore behind
      existing interfaces, selected by DATABASE_URL
- [ ] B.2 Store test suite parametrized over SQLite/Postgres
      (Postgres skipped without test URL; CI provides it)

## C. Monitoring

- [ ] C.1 Drift reference builder script + frozen JSON
- [ ] C.2 PSI computation + ring buffer + /v1/metrics/drift
- [ ] C.3 Shadow scoring (challenger env, audit fields,
      divergence metrics, failure isolation)
- [ ] C.4 Tests: PSI math, drift endpoint bands/insufficient
      data, shadow response-from-champion + divergence

## D. Promotion and rollback

- [ ] D.1 promotion.py gate (checksums, ECE, policy cost
      non-inferiority, caps) + scripts/promote.py pointer write
- [ ] D.2 make_app reads serving pointer; prev pointer kept
- [ ] D.3 Tests: gate pass + each failure leaves pointer
      untouched
- [ ] D.4 Rollback rehearsal locally, timings recorded

## E. Erasure

- [ ] E.1 decisions.card_token column (migration-safe)
- [ ] E.2 DELETE /v1/cards/{card_token} + counts + auth
- [ ] E.3 Test: erasure removes history/decisions/profile,
      other cards untouched

## F. README and gate

- [ ] F.1 README product page, numbers cross-checked vs
      reports
- [ ] F.2 Full pytest + ruff + openspec validate --all
- [ ] F.3 Docker build verification where daemon exists;
      otherwise stated unverified pending CI
- [ ] F.4 Commit with receipts; report gate; PRD queue complete
