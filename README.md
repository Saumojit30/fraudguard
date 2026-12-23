# FraudGuard — real-time transaction fraud scoring

A production-shaped fraud scoring system: server-side
point-in-time velocity features, a calibrated LightGBM model,
and an amount-aware expected-cost policy that decides
**APPROVE / REVIEW / BLOCK** per transaction. Built change by
change under OpenSpec (`openspec/`), against a written PRD
(`PRD.md`) that answers, point by point, why the naive version
of this project fails in production.

The design rule throughout: **every number below is measured,
and every target that missed is stated as missed.**

## Measured results (frozen test split, touched once)

Dataset: Sparkov simulated transactions (CC0, SHA-256 verified),
1,852,394 rows, 0.521% fraud. Five chronological splits
(train/tune/calibrate/policy/test); test = 277,859 rows,
924 fraud (0.333%).

| Metric | Result |
|---|---|
| PR-AUC (prevalence baseline 0.0033) | **0.9508** |
| ROC-AUC | 0.9988 |
| Recall @ FPR 0.1% / 0.5% / 1% | 0.939 / 0.971 / 0.990 |
| Calibration ECE (gate ≤ 0.02) | **0.000062 — PASS** |
| Alert precision / recall | 0.516 / 0.952 |
| Decision mix | 99.39% approve, 0.30% review, 0.32% block |

Money, per 10k transactions under stated cost assumptions
(chargeback fee $15, recovery 20%, review $5, block-legit
$25 + 2%; sensitivity grid in the evaluation report):

| Policy | Cost / 10k |
|---|---|
| Approve everything | $14,415 |
| Rules baseline | $8,182 |
| ML @ fixed 0.50 threshold | $1,125 |
| **ML + expected-cost policy** | **$432** |

Savings vs the best baseline: $692/10k, 95% cluster-bootstrap
CI [$379, $1,008] (500 resamples by card).

## Serving, measured

- **Correctness replay:** 2,000 test transactions through the
  real HTTP API, **100% decision agreement** with the offline
  frozen pipeline — no train/serve skew.
- **Load:** 20 req/s sustained on 1.5 shared CPUs, server
  P50 38ms, **P99 421ms — the 50ms P99 target FAILS on this
  machine** and is not claimed. Saturation ≈13–20 req/s
  single worker; 2 workers measured worse (SQLite write
  contention). Deployed latency will be reported separately
  from local numbers, never conflated.
- Optimization journey, measured: 3.2 → 20 req/s achieved via
  per-thread SQLite connections and single-commit
  decision+history writes; sequential client P50 218ms → 36ms.

## How it works

```mermaid
flowchart LR
    C[Client: authorization-time facts only] -->|POST /v1/score| API[FastAPI service]
    API --> H[(History store<br/>SQLite / Postgres)]
    H --> F[Server-side point-in-time features<br/>shared offline/online code, parity-tested]
    F --> M[LightGBM + isotonic calibration<br/>checksum-verified bundle]
    M --> P[Expected-cost policy<br/>amount-aware, review/block caps]
    P --> D{APPROVE / REVIEW / BLOCK<br/>+ reason codes}
    API --> A[Audit queue + outbox]
    API --> DR[Drift PSI + shadow scoring]
```

Key decisions, and why:

- **Trust boundary.** Clients never supply velocity features —
  the schema rejects them (422). Features are computed
  server-side from card history, strictly prior to the
  transaction, with the same code offline and online
  (parity-tested at 1e-9).
- **Five splits, not two.** Train / tune / calibrate / policy /
  test, chronological. Calibration and threshold-setting never
  reuse tuning data; test is touched once per frozen candidate.
- **Calibration before policy.** The cost policy consumes
  probabilities, so isotonic calibration (selected by CV inside
  the calibrate split) comes first, gated on ECE.
- **Amount-aware decisions.** A fixed threshold contradicts
  amount-dependent fraud cost. The policy compares expected
  cost of approve/review/block per transaction, with
  review ≤2% and block ≤0.5% capacity caps. On the policy
  split the caps held unconstrained (multipliers 1.0).
- **SMOTE was an ablation, and it lost.** Near-tie on PR-AUC
  (0.9800 vs 0.9807 tune), rejected on complexity. Class
  weighting hurt ranking badly (logistic PR-AUC 0.66 → 0.45).
- **Degraded modes decided in advance.** History store down →
  transaction-only features, `degraded: true`, REVIEW floor
  ≥$200. Audit down → bounded queue + JSONL outbox. Bundle
  missing/corrupt → readiness 503, no fallback model.
- **Promotion only through a gate.** Checksums, Policy-split
  ECE, cost non-inferiority vs champion, caps — the serving
  pointer is written only on full pass. Rollback = repoint +
  restart, rehearsed (~3s to ready locally).
- **Monitoring.** Drift PSI vs frozen training reference
  (warn >0.1, alarm >0.2, insufficient-data state under 200
  samples), champion/challenger shadow scoring with divergence
  metrics, delayed-label (45-day maturation) replay evaluation
  — labelled replay, never "live" precision/recall.

## Run it

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python scripts/download_data.py        # Sparkov, hash-verified
PYTHONPATH=src .venv/bin/python -m pytest -q     # fixture-only, no data needed
```

Full pipeline (ingest → features → train → policy/evaluate →
seed → serve) is scripted under `scripts/`; see `PRD.md` §17
for the change queue that built it. Docker:

```bash
FRAUDGUARD_API_KEY=... docker compose up --build   # api + Postgres
```

The model bundle is not in git. A clean clone retrains it from
the dataset script; the Dockerfile copies `artifacts/bundle` +
`artifacts/policy.json` when present and verifies checksums at
startup either way. Without a bundle the service reports
readiness 503 honestly. `render.yaml` carries the Render
blueprint (secrets via dashboard, never git).

## API

- `POST /v1/score` — API key, idempotent on `transaction_id`
  (replay returns the stored response; same id, different
  payload → 409). Unknown category scores as `__unknown__`;
  non-USD → 422.
- `GET /health/live`, `GET /health/ready` — liveness is
  process-only; readiness requires bundle + store.
- `GET /v1/metrics/summary`, `GET /v1/metrics/drift` —
  authenticated; decision mix, latency percentiles, audit
  depth, shadow divergence, drift PSI.
- `DELETE /v1/cards/{card_token}` — erasure of history,
  decisions, profile. The append-only audit stream is not
  rewritten; it carries tokens/amounts/decisions only, no PII.
  That retention tension is deliberate and documented.

## Limitations — what this system does not prove

If you take one section seriously, take this one. The numbers
above are real measurements, but they measure this system on
simulated data, on one small machine, under cost assumptions I
chose. Here is what that means in plain terms.

**The data is simulated, and easier than reality.**
Sparkov generates fraud with a clear signature — fraudulent
transactions are typically ~$390, legitimate ones ~$48 — so a
model can separate them far more easily than real fraud, where
attackers deliberately mimic normal spending. PR-AUC 0.95
therefore proves the pipeline is correct (features, splits,
calibration, policy all work end to end), not that a bank
would see 0.95. On real data, expect materially worse ranking
and a much harder precision/recall trade-off.

**The savings number is an upper bound, not a forecast.**
In replay, a transaction the system blocks still appears in
the card's later history, because the dataset was recorded
without this system intervening. In production, blocking
changes what happens next — the fraudster adapts, retries
smaller, or moves on. That feedback loop is absent here, so
the $432-vs-$14,415 comparison overstates real savings. Treat
it as "the policy logic is sound under these assumptions,"
not "this saves 97%."

**The money math depends on costs I assumed.**
Review cost ($5), chargeback fee ($15), recovery rate (20%),
and the cost of blocking a good customer ($25 + 2%) are
plausible placeholders, not figures from a real issuer. The
sensitivity grid shows the policy still wins across a range
($313–$754 per 10k), but the exact decision boundaries —
especially which small transactions get approved — move with
these inputs. A real deployment starts by replacing them with
the business's actual numbers.

**New cards are the weak spot.**
With no transaction history, the model has little context:
measured PR-AUC drops from 0.990 (full history) to 0.873
(zero history), and the block rate jumps to ~4.7% — the system
blocks what it cannot contextualize, which in production
means turning away new legitimate customers. This is served
as evaluated, flagged with a `FIRST_TRANSACTION_FOR_CARD`
reason code, rather than silently capped after evaluation.
A production version needs a deliberate cold-start policy
(e.g. step-up verification instead of blocking).

**Small fraud mostly gets through — on purpose, but know it.**
For $25–100 transactions, recall is only 0.647. That is the
cost policy working as designed: reviewing a $40 transaction
costs more than the expected fraud loss, so it approves. If
your fraud problem is high-volume small-ticket testing, this
policy shape is wrong for you until the costs say otherwise.

**Latency is proven only up to a point.**
The service sustained 20 req/s locally with P50 38ms, but P99
was 421ms against a 50ms target — a miss, on 1.5 shared CPUs
with SQLite. That tells you the request path has no
catastrophic bottleneck (it started at 3.2 req/s before
profiling), not that it meets a production latency SLO.
Deployed numbers on real hardware with Postgres still need to
be measured and will be reported separately, never blended
with local ones.

**What is verified, and where.**
SQLite serving, the full test suite, and every metric above
were measured locally. The Postgres store and Docker image
are verified by CI against a real Postgres service container
(run 51257272495, both jobs green). Nothing here has served
real traffic, real chargebacks, or real adversaries — drift
monitoring and shadow scoring exist precisely because the
first real distribution shift is still ahead of this system,
not behind it.
