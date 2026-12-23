# Tasks: simulator and load test

Implementation starts only after author approval of this proposal
(including Decisions 1–3). Gate = proposal.md Acceptance gate.
Check items off as verified, with evidence noted next to the item.

## A. Simulator

- [ ] A.1 `scripts/simulate.py`: server subprocess lifecycle,
      fresh DB copy per run, async paced replay, per-request
      client/server latency + status recording
- [ ] A.2 Correctness mode: sequential 2k replay vs offline
      frozen-pipeline decisions/probabilities, divergence list
- [ ] A.3 Load mode: 10k rows at 5/10/20/40 req/s, workers 1
      vs 2 at 20 req/s, report JSON + Markdown
- [ ] A.4 Delayed-label join (45-day maturation) and replay
      precision/recall/cost in the report
- [ ] A.5 Seed-speed pragmas in `seed_history.py`, re-measure

## B. Optimization (only what measurement justifies)

- [ ] B.1 Profile request path at 20 req/s; apply pragma/worker
      wins, re-measure each
- [ ] B.2 Summary cache only if profiling demands it and
      as-of safety is proven by tests; otherwise document skip

## C. Tests and closing

- [ ] C.1 Unit tests: pacer rate, delayed-label join excludes
      immature labels, report percentile math, DB-copy isolation
- [ ] C.2 Full runs executed; report written with target
      verdict and machine context
- [ ] C.3 `pytest` green, `ruff` clean, `openspec validate --all`
      passes — outputs recorded
- [ ] C.4 Commit with receipts; report gate to author before
      proposing Change 7; archive only on author approval
