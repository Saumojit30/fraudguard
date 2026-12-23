# Design: scoring API

Source: PRD §12–§13. I serve the frozen Change 3 bundle +
Change 4 `policy.json` through the Change 2 online feature path.
Nothing in the model, features, or policy changes here.

## Request flow

```text
POST /v1/score
  -> auth (X-API-Key, constant-time compare) + rate limit
  -> Pydantic validation (strict; unknown category -> __unknown__)
  -> idempotency check: stored decision? return it verbatim
  -> history lookup (prior rows + card summary)   [degraded if down]
  -> compute_features (shared online path, fs-1)
  -> model raw score -> calibrator -> p
  -> cost policy decide(p, amount) [+ REVIEW floor if degraded & >=$200]
  -> reason codes
  -> audit enqueue (bounded queue -> outbox on failure)
  -> history append + decision record (one SQLite transaction)
  -> response with versions, degraded flag, inference_ms
```

## Schema

Request fields exactly as PRD §13.1: `transaction_id`,
`card_token`, `timestamp`, `amount`, `currency` (USD only for
now, others 422 — the model was trained on USD amounts and I
won't silently score euros as dollars), `merchant_id`,
`merchant_category`, optional `merchant_lat`/`merchant_long`.
Extra fields are rejected (`extra="forbid"`) — a client sending
`velocity_1h` gets a 422, which is the trust boundary working.
Amount must be > 0 and ≤ ceiling (env, default $100,000).
Timestamp must parse as ISO-8601 and not be >5 min in the
future. Card coordinates are not in the request: geo distance
uses merchant coordinates vs. the card's prior merchant
locations from history, exactly as offline.

One input needs care: `log_geo_distance_km` is card-home to
merchant, and card home is not in the request (clients must not
supply it — a fraudster would just claim to live next door).
The issuer knows the cardholder's home coordinates, so I keep a
server-side `card_profiles` table (card_token -> home lat/long),
seeded alongside history; the API looks it up by card_token.
Unknown card -> NaN geo distance, scored anyway. This keeps the
serving feature identical to the offline definition I
parity-tested in Change 2, with no client-supplied geography.

## Stores (SQLite, one file, WAL)

- `transaction_history` — existing Change 2 store, extended
  with `decision` flag column.
- `decisions` — idempotency/audit record: transaction_id PK,
  request hash, probability, decision, reason codes, versions,
  degraded, inference_ms, created_at. Replay returns this row's
  response. Same transaction_id with a *different* payload is a
  409, not a silent replay — idempotency keys must not become a
  way to launder a changed transaction.
- Audit writes go through a bounded queue (default 10,000) with
  a background flusher; on DB failure records spill to an
  append-only JSONL outbox and flush on recovery. Queue depth
  and dropped count exposed in metrics. Scoring never blocks on
  audit, but audit loss is counted and visible.

## Degraded modes

| Failure | Behaviour |
|---|---|
| History lookup raises | Transaction-only features (empty prior + empty summary), `degraded: true`, REVIEW floor at amount ≥ $200, history append still attempted after |
| Audit DB down | Queue + outbox, counters in metrics, scoring continues |
| Bundle/policy missing or checksum mismatch at startup | App starts, `/health/ready` fails, `/v1/score` returns 503. No fallback model. |
| Rate limit exceeded | 429 + `Retry-After` |

## Config (env)

`FRAUDGUARD_API_KEY` (required; no default key in code),
`FRAUDGUARD_BUNDLE_DIR`, `FRAUDGUARD_POLICY_PATH`,
`FRAUDGUARD_DB_PATH`, `FRAUDGUARD_AMOUNT_CEILING`,
`FRAUDGUARD_RATE_LIMIT_RPS`. Tests inject config directly.

## Risk tier

From calibrated p: LOW < 0.01, MEDIUM < 0.10, HIGH < 0.50,
CRITICAL ≥ 0.50. Display only; the decision comes from the cost
policy, and the two can legitimately disagree (small amount,
high p, still APPROVE — expected loss below review cost). That
disagreement is correct behaviour and the README will say so.

## Alternatives I considered

- **Postgres now:** right for deployment, wrong for this
  change — no server on this machine to test against honestly.
  The protocol boundary makes it a Change 7 swap.
- **Redis history cache:** PRD says only if load testing shows
  the history query dominating. Change 6 measures first.
- **Synchronous audit write:** couples scoring latency and
  availability to the audit DB; the queue/outbox is the
  standard answer and its failure modes are testable.
