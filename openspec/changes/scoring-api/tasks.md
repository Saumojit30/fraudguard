# Tasks: scoring API

Implementation starts only after author approval of this proposal
(including Decisions 1–3). Gate = proposal.md Acceptance gate.
Check items off as verified, with evidence noted next to the item.

## A. Service core

- [x] A.1 Add fastapi/uvicorn/httpx deps; `src/fraudguard/api/`
      package with env config (no default API key in code)
- [x] A.2 Schemas: strict request (extra fields forbidden),
      unknown category -> `__unknown__`, amount/timestamp/currency
      validation, response model with versions + degraded +
      inference_ms
- [x] A.3 Stores: extend history store with decision flag;
      `decisions` idempotency/audit table; `card_profiles`
      home-coordinate lookup; audit queue + JSONL outbox flusher
- [x] A.4 Scoring flow: auth + rate limit, idempotency (replay /
      409 on payload mismatch), history lookup, shared online
      features, bundle + policy decision, reason codes, degraded
      REVIEW floor, append-after-decision
- [x] A.5 Health live/ready (+ alias), metrics summary endpoint

## B. Tests (fixture bundle, no artifacts/ dependency)

- [x] B.1 Contract: happy path decision + reason codes + versions
- [x] B.2 Auth required on /v1/*; rate limit 429 + Retry-After
- [x] B.3 Validation: extra client feature field 422, negative
      amount 422, future timestamp 422, unknown category scored,
      missing merchant coords scored
- [x] B.4 Idempotency: replay identical, no double history
      append, payload mismatch 409
- [x] B.5 Degraded: history store failure -> degraded flag +
      REVIEW floor at >= $200, small amount still scored;
      audit outage -> outbox spill + counters; corrupt bundle ->
      readiness fails, score 503
- [x] B.6 Parity spot-check: API-scored fixture transaction
      matches offline feature computation

## C. Live smoke and closing

- [x] C.1 Start service with real bundle + policy.json, seed
      history + card profiles from processed data, score real
      transactions, verify decisions/replay/health; record
      measured local inference_ms samples (labelled local)
- [x] C.2 `pytest` green, `ruff` clean, `openspec validate --all`
      passes — outputs recorded
- [x] C.3 Commit with receipts; report gate to author before
      proposing Change 6; archive only on author approval

## Gate evidence (2026-12-23)

- pytest: **61 passed** (7 new API contract tests on a fixture
  bundle), ruff clean, openspec validate 9/9.
- Live smoke: seeded 1,574,535 pre-test transactions + 999 card
  profiles (seed took ~6.4 min — bulk-load optimization noted for
  Change 6), service ready with real bundle + policy.json.
  Sampled test transactions: fraud mostly BLOCK with reason
  codes (AMOUNT_9X_CARD_MEDIAN etc.), legit APPROVE p~0, replay
  identical, health/metrics correct.
- Latency finding, measured not hidden: first smoke p50 was
  **12.2 s** — summary() loaded a card's full history per request
  from a cold 435MB SQLite store. Fixed in two steps: SQL-
  aggregate summary, then a covering index
  (card_token, timestamp, amount, merchant_id, category, coords)
  making summary index-only (1-5 ms warm). Final smoke local
  inference p50 **83 ms**, p95 222 ms on this shared-CPU machine —
  still above the PRD 50 ms P99 target; load testing and further
  optimization (summary caching) are Change 6, and no P99 claim
  is made from these samples.
- Note: localhost calls need NO_PROXY/no_proxy set in this
  environment or httpx routes through a proxy and hangs.
