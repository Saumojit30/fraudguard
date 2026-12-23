# Simulator and load test — replaying the stream, measuring honestly

## Why

My scoring API works and the Change 5 smoke put local p50 at
83 ms after I fixed the history-summary bottleneck (it started
at 12.2 s). But ten hand-picked transactions are not a latency
claim. In this change I'm building the stream simulator from my
PRD: replay test-split transactions through the real HTTP API
in chronological order, at controlled rates, and measure what
actually happens — latency percentiles under load, error rates,
decision distribution, and where it breaks. The PRD target is
server-side P99 < 50 ms at 20 req/s sustained; this change is
where that target meets measurement, whichever way it falls.

I'm also closing the delayed-label loop here: in production,
fraud labels arrive as chargebacks weeks later, so "live
precision" is a fiction. My simulator records decisions first
and joins labels only after a simulated 45-day maturation,
exactly like the real evaluation path — and the report calls
it replay performance, never live performance.

## What Changes

- `scripts/simulate.py` — two modes:
  - **Correctness replay:** 2,000 test transactions, sequential,
    chronological, against a fresh copy of the seeded history
    DB. I compare API decisions/probabilities against the
    offline frozen pipeline on the same rows. Agreement should
    be near-perfect; any divergence is train/serve skew and I
    want to find it here, not in an interview.
  - **Load replay:** 10,000 test transactions at stepped rates
    (5 / 10 / 20 / 40 req/s, bounded concurrency), fresh DB copy
    per rate. Client-measured latency and server-reported
    `inference_ms` recorded separately, plus error rate,
    decision mix, degraded rate, audit queue depth.
- `artifacts/load_test_report.json` + `.md`: per-rate
  P50/P95/P99 (client and server-side), throughput achieved vs
  target, errors, and the honest verdict against the 50 ms P99
  @ 20 req/s target on this machine (1.5 shared CPUs — labelled
  as such; deployed numbers come in Change 7).
- Delayed-label evaluation: decisions joined to labels after
  simulated 45-day maturation; replay precision/recall/cost on
  the replayed subset, labelled replay, with the subset's
  prevalence stated.
- Seed-speed fix: bulk-load pragmas in `seed_history.py`
  (the Change 5 seed took ~6.4 minutes; that is a developer-
  experience bug worth fixing while I'm here).
- If P99 at 20 req/s misses the target, I profile the request
  path and apply the cheap wins inside this change (SQLite
  pragmas, summary caching, worker count) and re-measure.
  Redis stays out unless measurement says the history query
  dominates after those (PRD §12).

## Decisions I'm framing for approval

1. **Replay sizes:** 2k correctness + 10k load (PRD §4.5 already
   decided never to push the full 278k test split through
   HTTP). At 83 ms p50 sequential, 10k at stepped rates is
   minutes, not hours.
2. **Workers:** measure 1 vs 2 Uvicorn workers at 20 req/s and
   keep the better default, documented with numbers. Each
   worker loads its own model copy; SQLite WAL handles the
   shared DB.
3. **Optimization budget:** cheap wins only (pragmas, caching,
   workers). If P99 still misses on this machine, I report the
   miss with the profile showing why, rather than gold-plating
   infrastructure before deployment (Change 7) gives real
   hardware numbers.

## Out of scope

- Deployment, Docker, Postgres, Render (Change 7) — including
  deployed end-to-end latency, reported separately there.
- Drift monitoring and promotion automation (Change 7).
- Model/policy changes. If replay exposes skew, the fix is in
  the serving path, not retuning.

## Risks I'm watching

- **Concurrency vs chronology:** parallel replay can append a
  later transaction before an earlier one for the same card,
  perturbing velocity features vs offline. Correctness mode is
  sequential for exactly this reason; load mode measures
  latency, and its decision mix is indicative, not exact.
- **DB state pollution:** replay appends decisions/history, so
  every run starts from a fresh copy of the seeded DB. No run
  inherits another run's appends.
- **Machine noise:** 1.5 shared CPUs with other work running.
  I report the machine context next to every number and treat
  small differences as noise.
- **Rate limiter interference:** the API's 100 req/s per-key
  limit sits above my max test rate; the simulator asserts no
  429s sneak into latency numbers.

## Acceptance gate

1. Correctness replay: decision agreement vs offline ≥ 99% on
   2,000 rows, divergences explained row-by-row if any.
2. Load report: per-rate client + server P50/P95/P99, achieved
   throughput, error rate; verdict vs 50 ms P99 @ 20 req/s
   stated plainly, pass or fail, with machine context.
3. Delayed-label replay metrics reported as replay, with
   prevalence and maturation delay stated.
4. `pytest` green (simulator unit tests on fixture data),
   `ruff` clean, `openspec validate --all` passes.
