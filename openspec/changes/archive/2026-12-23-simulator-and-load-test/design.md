# Design: simulator and load test

Source: PRD §12 (latency budget), §14 (delayed labels). I replay
through the real HTTP API — no in-process shortcuts — because
the thing I'm measuring includes serialization, auth, SQLite,
and the audit queue.

## Mechanics

- Simulator spawns Uvicorn as a subprocess with env config
  (bundle, policy, run DB copy, API key), waits for
  `/health/ready`, replays, terminates. `NO_PROXY` set for
  localhost (learned in Change 5: httpx otherwise proxies and
  hangs in this environment).
- Each run copies the seeded DB (`artifacts/fraudguard.db`,
  pre-test history + card profiles) to a run-specific file.
  Replay appends never pollute the seed or the next run.
- Pacing: async httpx with a token-bucket pacer at the target
  rate and a concurrency cap (default 32). Achieved rate is
  measured, not assumed; if the server can't keep up, queueing
  shows up in client latency and achieved throughput drops —
  that is the measurement working.
- Rows: first N test-split transactions in chronological order
  (not sampled — stream realism over stratification; prevalence
  of the slice reported).

## Correctness comparison

Offline reference: frozen bundle + calibrator + policy applied
to the offline fs-1 features for the same 2,000 rows (the
Change 4 evaluation path). API decisions should match except
where online history legitimately differs: offline features
include all prior test rows; online appends every scored row
too, so sequential replay should agree almost exactly.
Probability tolerance 1e-6 for identical feature vectors;
decision agreement gate ≥ 99% with divergences listed.

## Delayed labels

Decisions recorded with simulated decision time = transaction
timestamp. Labels "mature" at timestamp + 45 days. Evaluation
joins only matured labels (all of them, post-replay, but the
join logic enforces the delay so the code path is the
production one). Report: precision/recall at alert, cost per
10k under policy assumptions, slice prevalence. Labelled
**replay** everywhere.

## Optimization levers, in order

1. SQLite pragmas on API connections: `synchronous=NORMAL`,
   larger `cache_size`, `temp_store=MEMORY` (WAL already on).
2. Uvicorn workers 1 vs 2 at 20 req/s.
3. In-process card-summary cache keyed by (card_token,
   history_depth) invalidated on append — only if profiling
   shows summary queries dominating after 1–2. Cache must not
   break as-of semantics: key includes the before-timestamp
   bucket or it is only valid for monotonic stream time, which
   replay is but production retries are not. If I can't make
   it safe, I skip it and say so.
4. Seed bulk-load pragmas (synchronous=OFF during seed only,
   index built after load).

Each lever measured before/after at 20 req/s; kept only if it
helps beyond noise.

## Report shape

Per rate: target vs achieved req/s, client P50/P95/P99,
server `inference_ms` P50/P95/P99, error count by status,
decision mix, degraded count, audit depth/dropped at end.
Plus correctness agreement, delayed-label replay metrics,
machine context (CPUs, RAM, DB size), and the target verdict.
