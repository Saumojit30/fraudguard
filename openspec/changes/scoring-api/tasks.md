# Tasks: scoring API

Implementation starts only after author approval of this proposal
(including Decisions 1–3). Gate = proposal.md Acceptance gate.
Check items off as verified, with evidence noted next to the item.

## A. Service core

- [ ] A.1 Add fastapi/uvicorn/httpx deps; `src/fraudguard/api/`
      package with env config (no default API key in code)
- [ ] A.2 Schemas: strict request (extra fields forbidden),
      unknown category -> `__unknown__`, amount/timestamp/currency
      validation, response model with versions + degraded +
      inference_ms
- [ ] A.3 Stores: extend history store with decision flag;
      `decisions` idempotency/audit table; `card_profiles`
      home-coordinate lookup; audit queue + JSONL outbox flusher
- [ ] A.4 Scoring flow: auth + rate limit, idempotency (replay /
      409 on payload mismatch), history lookup, shared online
      features, bundle + policy decision, reason codes, degraded
      REVIEW floor, append-after-decision
- [ ] A.5 Health live/ready (+ alias), metrics summary endpoint

## B. Tests (fixture bundle, no artifacts/ dependency)

- [ ] B.1 Contract: happy path decision + reason codes + versions
- [ ] B.2 Auth required on /v1/*; rate limit 429 + Retry-After
- [ ] B.3 Validation: extra client feature field 422, negative
      amount 422, future timestamp 422, unknown category scored,
      missing merchant coords scored
- [ ] B.4 Idempotency: replay identical, no double history
      append, payload mismatch 409
- [ ] B.5 Degraded: history store failure -> degraded flag +
      REVIEW floor at >= $200, small amount still scored;
      audit outage -> outbox spill + counters; corrupt bundle ->
      readiness fails, score 503
- [ ] B.6 Parity spot-check: API-scored fixture transaction
      matches offline feature computation

## C. Live smoke and closing

- [ ] C.1 Start service with real bundle + policy.json, seed
      history + card profiles from processed data, score real
      transactions, verify decisions/replay/health; record
      measured local inference_ms samples (labelled local)
- [ ] C.2 `pytest` green, `ruff` clean, `openspec validate --all`
      passes — outputs recorded
- [ ] C.3 Commit with receipts; report gate to author before
      proposing Change 6; archive only on author approval
