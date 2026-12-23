# Scoring API — serving the frozen model behind a trust boundary

## Why

I have a calibrated model and a cost policy with a frozen test
verdict (PR-AUC 0.9508, ECE 0.000062, $432/10k vs $14,415
approve-all). Now I'm putting it behind the API contract from
PRD §13 so it can actually score transactions in real time —
with the trust boundary I designed from the start: clients send
authorization-time facts only, and I compute every velocity and
history feature server-side from my own history store. A client
that could supply its own "transactions in last hour" could lie
its way past the model; this API makes that structurally
impossible.

## What I'm building

- `src/fraudguard/api/` — FastAPI service:
  - `POST /v1/score` per PRD §13.1: strict Pydantic schema
    (authorization-time facts only), `X-API-Key` auth,
    idempotency on `transaction_id` (repeat returns the stored
    decision, never re-scores, never double-appends history),
    unknown `merchant_category` mapped to `__unknown__` instead
    of a 422, missing merchant coordinates scored with NaN geo
    features, future timestamp (>5 min) rejected, amount
    ceiling enforced.
  - Response carries calibrated probability, decision, risk
    tier, up to 3 reason codes, model/policy/feature-schema
    versions, `degraded` flag, and measured `inference_ms`.
  - `GET /health/live` (process only) vs `GET /health/ready`
    (model loaded + checksum verified + history reachable),
    `/health` as readiness alias (PRD §13.2).
  - `GET /v1/metrics/summary` (auth): scored count, decision
    rates, degraded rate, latency percentiles, audit queue
    depth. Drift metrics come with monitoring in Change 7.
  - Per-key in-process rate limiting (`429` + `Retry-After`).
- Serving path reuses exactly what I already verified: online
  feature computation with offline parity (Change 2), checksum-
  verified artifact bundle (Change 3), frozen `policy.json`
  (Change 4). No second implementation of anything.
- History append after decision (blocked transactions included
  with their decision flag, counting toward velocity — repeated
  blocked attempts are signal).
- Degraded modes decided in advance (PRD §13.3):
  - History store down mid-traffic → transaction-only features,
    `degraded: true`, decision floored at REVIEW for
    amount ≥ $200. I never silently approve large transactions
    blind.
  - Audit store down → bounded in-process queue + on-disk
    outbox, flushed on recovery, depth/dropped counters in
    metrics. Audit loss is visible, never silent.
  - Model artifact missing/corrupt at startup → readiness
    fails, no traffic, no silent fallback model.

## Decisions I'm framing for approval

1. **Store: SQLite now, Postgres at deployment (Change 7).**
   The `HistoryStore` protocol from Change 2 already isolates
   this; SQLite keeps this change testable end-to-end on this
   machine, and the Postgres swap is a deployment concern with
   the same interface. Audit/idempotency tables live in the
   same SQLite file for now.
2. **Cold-start behaviour: serve the evaluated policy as-is.**
   Change 4 measured the block-rate explosion on new cards
   (~4.7% at zero history). I'm not silently capping decisions
   post-evaluation — that would invalidate the test verdict's
   meaning. Instead the response surfaces
   `FIRST_TRANSACTION_FOR_CARD`, metrics will slice cold-start
   rate, and if the simulator (Change 6) shows it hurting, a
   guard becomes its own evaluated change.
3. **Rate limit default 100 req/s per key**, in-process token
   bucket, configurable by env. Enough to prove the mechanism;
   distributed limiting is out of scope for a single instance.

## Out of scope

- Simulator and load testing (Change 6) — latency numbers here
  are per-request `inference_ms` only, no P99 claims yet.
- Docker/Render/Postgres deployment, drift monitoring,
  champion/challenger, promotion automation (Change 7).
- Any model/policy change. The bundle and `policy.json` are
  frozen inputs; this change wires them, it does not tune them.

## Risks I'm watching

- **Train/serve skew** is the classic failure: mitigated by the
  shared feature code and parity tests, plus an API-level test
  scoring a fixture transaction whose offline features are known.
- **Idempotency vs history append ordering:** the stored-decision
  check, scoring, audit, and append must be atomic enough that
  a retry can neither double-append nor return a different
  decision. SQLite transaction around append + decision record.
- **Latency honesty:** SQLite history lookup on this machine is
  not the deployed number; I report measured local
  `inference_ms` only and leave P99-under-load to Change 6.

## Acceptance gate

1. `pytest` green: contract tests (auth, validation incl.
   unknown category and future timestamp, idempotent replay,
   degraded history mode with REVIEW floor, audit queue on
   outage, readiness vs liveness, rate limit), ruff clean,
   `openspec validate --all` passes. Tests train a tiny fixture
   bundle — they never depend on `artifacts/`.
2. Live smoke: service started locally with the real bundle +
   `policy.json`, seeded history, a scored transaction returns
   a sane decision with reason codes; replay returns identical
   response; health endpoints behave.
3. No latency or throughput claims beyond measured local
   `inference_ms` samples, labelled as such.
