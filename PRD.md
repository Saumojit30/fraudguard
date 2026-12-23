# PRD: FraudGuard — Real-Time Credit Card Fraud Scoring Service (ML-04)

Version: 2.0 (2026-12-23) · Status: approved for OpenSpec decomposition,
implementation not started · Owner: Saumojit30

This PRD replaces the v1 draft after a hiring-manager-style review. Every
major criticism from that review is answered in the design below and
cross-referenced in §18 (Review-response map). The v1 design — model zoo
on raw columns, two global thresholds, client-supplied velocity features,
uncalibrated probabilities — is explicitly superseded.

---

## 1. Problem statement

Payment processors lose money to fraudulent transactions, and lose
customers to over-aggressive fraud rules. Both errors have a price, and
the prices are asymmetric and amount-dependent: missing a $500 fraud
costs roughly $500 plus a chargeback fee; friction on a legitimate $10
purchase costs a few dollars of support/abandonment risk. A scoring
system that optimizes accuracy, or applies one global probability
threshold to every amount, is optimizing the wrong thing.

FraudGuard is a leakage-free ML pipeline and low-latency REST scoring
service that:

1. computes **point-in-time cardholder-history features server-side**
   (velocity, amount deviation, merchant novelty, geo-velocity) from a
   transaction-history store — never trusting the client to supply them;
2. outputs a **calibrated** fraud probability (0.84 means ~84%);
3. converts probability + amount into an **APPROVE / REVIEW / BLOCK**
   decision by minimizing expected cost per action, subject to a
   **review-capacity cap** (a review queue has finite humans);
4. persists every decision to an audit log, monitors score/feature
   drift, and handles delayed fraud labels honestly.

### 1.1 Why this project, honestly

Fraud detection is one of the most common portfolio projects on GitHub.
A Logistic Regression / Random Forest / LightGBM comparison on raw
dataset columns behind FastAPI + Docker is a template, and this
portfolio already proves FastAPI + Docker + CI + model versioning
elsewhere (Product Defect Detection). FraudGuard therefore only earns
its place by proving **tabular-ML depth** that those projects do not:

- point-in-time-correct feature engineering with offline/online parity;
- probability calibration as a first-class, measured step;
- amount-aware expected-cost decisioning under an operational cap;
- prevalence, label-delay, and drift realism.

If those four are not delivered, the project should not be presented as
a differentiator. That is the bar this PRD sets.

## 2. Goals and non-goals

### 2.1 Goals

- **G1 Leakage-free by construction and by test.** Chronological splits;
  every fitted statistic (scaler, encoder, target aggregate, calibrator,
  policy parameter) fit only on data strictly before the data it is
  applied to; automated leakage tests in CI (§11).
- **G2 Calibrated probabilities.** Measured with Brier score, ECE, and a
  reliability curve on the untouched test split; calibration is a gate,
  not a nicety, because the decision policy consumes probabilities as
  probabilities (§8).
- **G3 Business-aligned decisions.** Expected-cost policy (§9) evaluated
  as cost per 10k transactions vs. approve-all, vs. a 0.50 threshold,
  and vs. a hand-written rules baseline, with bootstrap confidence
  intervals.
- **G4 Low-latency serving.** Server-side P99 < 50 ms for single-record
  scoring in the local container at 20 req/s sustained, with a latency
  budget per stage (§12). End-to-end deployed latency is measured and
  reported separately and is **not** claimed under the same number.
- **G5 Auditability and operability.** Every decision persisted with
  model/policy/feature-schema versions; drift metrics; explicit
  degraded-mode behaviour when dependencies fail (§13, §14).
- **G6 Reproducibility.** Dataset hash, git SHA, library versions, seeds,
  and full config recorded with every artifact; a fresh clone + the
  documented commands reproduces training on the synthetic fixture, and
  on the real dataset once it is placed in `data/raw/`.

### 2.2 Non-goals

- No checkout UI, no live Stripe/Visa integration, no real PAN anywhere.
- No online/streaming retraining, no Kafka, no Kubernetes, no feature
  store platform. A Postgres history table with the right indexes is the
  feature store at this scale; Redis is a documented later option, not
  a v1 dependency.
- No deep-learning sequence models. Gradient-boosted trees on
  well-engineered tabular features are the right tool here; a sequence
  model is a possible later experiment, not a launch requirement.
- No claim of real-world fraud performance. The dataset is synthetic
  (§4.3); all numbers are reported as synthetic-data results.

## 3. Users and use cases

- **Primary (fictional) user:** a payment processor's risk team
  integrating `POST /v1/score` into an authorization path, and human
  reviewers working the REVIEW queue with reason codes.
- **Actual user:** the author, demonstrating ML-engineering depth to
  hiring managers for ML Engineer roles, especially fintech/risk.
- **Use cases:** (a) score a transaction in the authorization path;
  (b) replay a held-out stream to measure latency and decision quality;
  (c) retrain, calibrate, re-derive the policy, and promote or reject a
  candidate model through a gate; (d) inspect drift and decision rates;
  (e) explain, in an interview, every design choice in this document.

## 4. Dataset

### 4.1 Choice: Sparkov simulated transactions (one dataset, decided)

The v1 draft said "Dataset 2026 **or** Sparkov". That is resolved:
**Sparkov** (Kaggle `kartik2112/fraud-detection`, generated with Brandon
Harris's Sparkov tool). Reasons it fits this design and the other
candidate did not:

- It has **card identity and timestamps** (~1,000 cards, ~800 merchants,
  Jan 2019 – Dec 2020), which is what makes server-side velocity/history
  features possible at all. A dataset of anonymized PCA components
  cannot support the core feature design.
- Fraud prevalence is **~0.5%** (reported: fraudTrain 1,296,675 rows at
  ~0.58%, fraudTest 555,719 rows at ~0.39%), close to real card-fraud
  rates — unlike a 2% dataset, where a 1% FPR looks deceptively safe.
- It has merchant and cardholder coordinates, enabling geo-distance and
  impossible-travel features.

**Verified 2026-12-23** (files downloaded and checksum-verified, §4.2;
full record in `data/README.md`): fraudTrain 1,296,675 rows, 7,506
fraud (0.5789%), 2019-01-01 → 2020-06-21; fraudTest 555,719 rows,
2,145 fraud (0.3860%), 2020-06-21 → 2020-12-31; 983 / 924 distinct
cards per file, 693 distinct merchants observed (of the ~800 pool),
14 categories, no duplicate `trans_num`, no nulls in checked columns.
Total 1,852,394 rows, 9,651 fraud (0.521%). The provided train/test
files are concatenated and **re-split by us** (§5); we do not inherit
Kaggle's split blindly.

### 4.2 Acquisition and licensing

- The dataset is **CC0 1.0** (public domain dedication, per the Kaggle
  data card). Kaggle itself requires an account, so acquisition uses a
  public Hugging Face mirror (`SlimG/transactions`) of the same two
  CSVs, **verified by SHA-256 against the canonical Kaggle file
  hashes** (`fd713920…` fraudTrain, `12d553ab…` fraudTest — full
  hashes in `data/README.md`). Both files verified OK on 2026-12-23
  and are present in `data/raw/` (479 MB total, gitignored, never
  committed). `scripts/download_data.py` (Change 1) reproduces this:
  mirror download + checksum verification, Kaggle CLI as alternative.
- **Mirror warning, learned the hard way:** another public mirror
  (`dazzle-nu/CIS435-CreditCardFraudDetection`) was downloaded first
  and **rejected** — it is Excel-truncated at 1,048,575 rows with
  reformatted dates and precision-destroyed card numbers. Any future
  re-download must pass checksum verification before use; row counts
  alone would not have caught the precision loss.
- **CI never needs Kaggle.** A seeded synthetic fixture generator
  (`src/fraudguard/data/synthetic.py`) produces a small dataset with the
  identical schema, planted velocity/amount fraud patterns, and known
  ground truth. All unit/leakage/parity tests run on the fixture. Real
  training runs locally on Sparkov. This separation is what makes the
  repo clone-and-test-able by a reviewer.

### 4.3 Known dataset limitations (state them, don't hide them)

- **Synthetic.** Fraud patterns are whatever the simulator planted;
  feature importances and PR-AUC will partly reflect simulator choices.
  A suspiciously high PR-AUC is a leakage/artifact alarm to investigate,
  not a result to celebrate.
- **Only ~1,000 cards.** Every card appears in every split; the model
  can memorize card-level behaviour. Cold-start performance (new card,
  no history) is therefore measured explicitly by history-truncation
  simulation (§10.4), and card identity itself is never a model feature.
- **Labels are instant and perfect in the data; in production they are
  neither** (chargebacks arrive 30–90 days later, some fraud is never
  reported). §14 designs for delayed labels; evaluation numbers are
  labelled "offline replay with known labels".
- **Counterfactual gap.** History contains fraud transactions that a
  live system would have blocked; velocity features computed over them
  are slightly optimistic vs. production. Noted as a threat to validity,
  not "fixed" by inventing data.

### 4.4 Column disposition

| Column | Disposition |
|---|---|
| `trans_date_trans_time`, `unix_time` | Timestamp (UTC-normalized); source of time features |
| `cc_num` | **Never stored raw.** HMAC-SHA256 with a server secret → `card_token`; used only as history key, never as a model feature |
| `merchant`, `category` | Merchant ID (hashed), category; channel derived from category suffix (`_pos` vs `_net`) |
| `amt` | Amount; log-transformed feature + policy input |
| `lat`, `long`, `merch_lat`, `merch_long` | Only derived distances/speeds are features; raw coordinates not persisted in audit log |
| `first`, `last`, `street`, `dob`, `gender`, `job`, `city`, `state`, `zip`, `city_pop` | **Dropped at ingestion.** PII and/or protected-attribute proxies (gender, age via dob, geography via zip/city) are excluded from features by design (§15) |
| `trans_num` | Transaction ID; idempotency key |
| `is_fraud` | Target |

### 4.5 Size and compute budget (estimates, verified at ingestion)

1.85M rows sounds large; for tabular ML it is small-to-medium, and the
size is load-bearing: at ~0.5% prevalence it yields ~9,600 fraud
cases, so even the 10% calibrate/policy splits hold ~950 positives
each — enough for calibration curves, ECE, and bootstrap CIs. A 100k-row
dataset at realistic prevalence would starve every split after train.

| Resource | Estimate | Notes |
|---|---|---|
| Raw CSVs on disk | a few hundred MB | Kaggle download; gitignored, never committed |
| Processed parquet | ~50–100 MB | PII dropped, 11 canonical columns, compressed |
| RAM, canonical frame | ~100–200 MB | With category/float32 dtype discipline; naive object-string pandas can reach ~1 GB, still within this VM's ~6–8 GB |
| Feature engineering | minutes, CPU | Groupby/rolling over ~1,000 cards; copies are the memory risk, managed with float32 + in-place ops |
| One LightGBM fit (train split ~925k × ~30 features) | ~0.5–2 min CPU | Histogram method; the 40-trial search budget (§7.2) is therefore ~20–60 min wall time — the real cost, capped in advance |
| History store | 1.85M indexed rows | Trivial for Postgres/SQLite; simulator bulk-seeds history and replays only 1k–10k transactions, never the full test split through HTTP |

If download size ever becomes the blocker, the correct shrink is a
**contiguous time window** (e.g. last 12 months), never random row
subsampling — thinning transactions destroys the velocity features
the project exists to demonstrate.

## 5. Splitting strategy

Five chronological splits by transaction timestamp (fractions by row
count after sorting; exact cut timestamps recorded in the run metadata):

| Split | Share | Used for | Never used for |
|---|---|---|---|
| Train | 50% | Fitting models, encoders, scalers | — |
| Tune | 15% | Hyperparameter search, early stopping, model selection | Calibration, policy, final claims |
| Calibrate | 10% | Fitting Platt/isotonic calibrator | Model selection |
| Policy | 10% | Deriving expected-cost policy + review-cap multiplier | Calibration, final claims |
| Test | 15% | **One** final evaluation of the frozen pipeline | Anything else |

Rules:

- `max(ts)` of each split < `min(ts)` of the next; asserted in code and
  in tests.
- Velocity/history features for a transaction may use earlier
  transactions from previous splits — that is not leakage, it is exactly
  what production knows at authorization time. What may **never** cross
  a boundary is a fitted statistic or a label from the future.
- Label-derived aggregates (e.g. merchant prior fraud rate, if used)
  must respect a **label-availability lag** (default 30 days): a
  transaction's label only enters aggregates for transactions at least
  30 days later. This models chargeback delay inside feature
  engineering. (Default v1: merchant fraud-rate feature is **off**
  unless the training change shows it earns its complexity under the
  lag rule.)
- Test is touched once per frozen candidate. If a bug forces a re-run,
  it is logged in the experiment record with the reason; test is never
  used to choose between variants.

## 6. Feature engineering (point-in-time)

### 6.1 The trust boundary (the v1 hole, closed)

The client sends only what an authorization request legitimately
contains: `transaction_id`, `card_token`, `timestamp`, `amount`,
`currency`, `merchant_id`, `merchant_category`, and optionally
merchant coordinates. (`channel` is **derived server-side** from the
category suffix — see below — not client-supplied.) **Velocity and history features are
computed server-side** from the history store. A client-supplied
`transactions_last_24h` field does not exist in the API; if sent, it is
ignored/rejected by strict schema validation.

### 6.2 Feature set v1

Transaction features (from the request itself):

- `log_amount`, amount band
- hour-of-day (sin/cos), day-of-week, is-weekend, is-night (00–05)
- merchant category (one-hot / native categorical), channel derived
  from the category suffix (`_net` → online, `_pos` → pos, otherwise
  `unknown`). Measured on the real data: only grocery/misc/shopping
  carry suffixes, so **59% of rows are channel=unknown**. A real
  processor knows the channel at authorization time, but this dataset
  does not record it for most categories — so training and serving
  both derive it by the same rule from category, rather than training
  on `unknown` and serving on a client-supplied value the model never
  saw. Category itself carries most of the signal anyway.
- geo distance cardholder-home → merchant (haversine, log), missing flag

History features (server-side, prior transactions of this `card_token`
only, strictly before current timestamp):

- velocity counts and amount sums: last 1h / 24h / 7d / 30d
- time since previous transaction (log minutes), missing = first seen
- amount vs. card history: ratio to median, robust z-score (median/MAD)
- merchant novelty: has this card used this merchant before; days since
  first use; same for category
- distinct merchants / categories in last 24h
- geo-velocity: distance from previous transaction's merchant location
  ÷ elapsed hours (impossible-travel signal), capped
- history depth: total prior count, days since first seen (cold-start
  indicators — the model must know when history features are absent
  rather than silently treating absence as zero risk)

All history features are NaN/flagged when history is absent; LightGBM
consumes NaN natively, the logistic baseline uses train-fit imputation
inside its pipeline.

### 6.3 Offline/online parity (non-negotiable)

One feature module (`src/fraudguard/features/`) with two execution
paths over the same definitions:

- **Offline:** vectorized over the sorted full dataset (groupby/shift/
  rolling with `closed='left'` semantics — current row never included).
- **Online:** given one request + history-store query results, compute
  the identical feature vector.

A parity test replays fixture/test rows through the online path
(history seeded, appended after each score, in timestamp order) and
asserts equality with the offline features within float tolerance.
Training/serving skew is treated as a bug class with a test, not a hope.

### 6.4 History store

Postgres table `transaction_history` (`card_token`, `ts`, `amount`,
`merchant_id`, `category`, `merch_lat`, `merch_long`, `decision`),
indexed on `(card_token, ts DESC)`. SQLite locally with identical
schema via SQLAlchemy. The simulator seeds it with all transactions
before the replay window and appends each scored transaction **after**
its decision, mirroring production. Retention/pruning policy documented
(keep 90 days online; older history only affects 30d windows + novelty,
so novelty flags are materialized per card/merchant pair before
pruning — or retention is simply "keep all" at portfolio scale and the
trade-off is written down).


## 7. Modelling

### 7.1 Candidates (progression with a hypothesis, not a zoo)

1. **Rules baseline** (no ML): e.g. BLOCK/REVIEW if amount > $X and
   night-time, or velocity count 1h ≥ N. Exists so "ML beats what?"
   has an honest answer in cost terms.
2. **Logistic Regression** (L2, `class_weight` variant compared):
   scaled numerics, one-hot category/channel, train-fit imputation.
   The interpretable baseline; its coefficients are sanity-checked
   against domain expectations (velocity ↑ risk, novelty ↑ risk).
3. **LightGBM** (primary): native categorical + NaN handling.
   `scale_pos_weight` ∈ {1, sqrt(neg/pos), neg/pos} compared on Tune —
   with the expectation that heavier weighting helps ranking slightly
   and hurts calibration, which §8 then has to repair. That trade-off
   is measured, not assumed.
4. **SMOTE ablation only:** SMOTE inside an `imblearn` pipeline on the
   training fold, one run, reported whatever the result. Prior
   expectation, stated in advance: synthetic minority points in
   velocity-feature space are unrealistic (a "halfway" transaction
   between two frauds is not a plausible transaction) and it will hurt
   precision/calibration. It is in the plan to be *evaluated and
   probably rejected with evidence*, not as a centrepiece.
5. Random Forest / XGBoost: optional, only if LightGBM results suggest
   a specific question they would answer. Not checklist items.

### 7.2 Training protocol

- Fixed seeds everywhere (`RANDOM_STATE=42`); LightGBM deterministic
  settings noted (threading can break exact determinism — recorded as
  a known limit, with seed + data hash as the reproducibility anchor).
- Hyperparameter search: bounded random search (≤ 40 trials) on Tune
  PR-AUC, early stopping on Tune; search space and budget recorded
  before running. No test-set peeking, no unbounded tuning until a
  number looks good.
- Class-imbalance handling, encoding, scaling, imputation: all inside
  sklearn/imblearn pipelines fit on Train only.
- Every run logged (MLflow if available, else structured JSON run
  records — the registry must not be a single point of failure for
  reproducibility): config, data hash, git SHA, split cut timestamps,
  metrics per split, artifact hash.
- Feature-importance sanity check: top features reviewed for leakage
  smells (e.g. any single feature with implausible dominance triggers
  investigation before results are reported).

## 8. Calibration

The decision policy multiplies probability by money. An uncalibrated
score makes that arithmetic fiction, so calibration is a pipeline stage
with its own split and its own acceptance criteria.

- Fit **Platt (logistic) and isotonic** calibrators on the Calibrate
  split; select on Calibrate Brier score (isotonic needs enough
  positives — with ~0.5% prevalence and ~185k calibrate rows, ~900
  positives, isotonic is viable but its step function is checked for
  overfit wiggles; Platt is the safer default if Brier is close).
- Report on Test: Brier score, ECE (10 bins), reliability curve,
  calibration slope/intercept — before vs. after calibration.
- **Gate:** a candidate whose test ECE > 0.02 (TARGET, to be confirmed
  against first real run) or whose reliability curve shows systematic
  overconfidence in the decision-relevant range (p ∈ [0.001, 0.5]) is
  not promotable, regardless of PR-AUC.
- Recalibration cadence in production: monthly or on drift alarm (§14),
  always on label-matured data (labels ≥ 45 days old), never on the
  data the policy was derived from.

## 9. Decision policy (expected cost, amount-aware, capacity-capped)

### 9.1 Why two global thresholds are wrong

With FN cost ≈ amount and FP cost ≈ $5, the break-even probability is
≈ `5 / (5 + amount)`: ~1% at $500, ~33% at $10. Any single `t_low` /
`t_high` pair is simultaneously too aggressive for small transactions
and too lax for large ones. The policy is therefore a function of
(probability, amount), not of probability alone.

### 9.2 Expected-cost formulation

Configurable cost parameters (defaults are **assumptions to sensitivity-
test**, §9.4 — not claimed as industry truth):

| Parameter | Default | Meaning |
|---|---|---|
| `chargeback_fee` | $15 | Fee per confirmed fraud |
| `recovery_rate` | 0.20 | Fraction of fraud amount recovered |
| `review_cost` | $5 | Ops + customer friction per REVIEW |
| `review_residual_fraud` | 0.10 | Fraction of fraud that still passes step-up 2FA |
| `block_legit_cost` | $25 + 2% of amount | Lost margin + expected churn cost of blocking a legitimate customer |

Expected cost per action, given calibrated `p` and amount `A`:

- `E[APPROVE] = p × ((1 − recovery_rate) × A + chargeback_fee)`
- `E[REVIEW]  = review_cost + p × review_residual_fraud × ((1 − recovery_rate) × A + chargeback_fee)`
- `E[BLOCK]   = (1 − p) × block_legit_cost(A)`

Decision = argmin expected cost. The three zones emerge from the cost
structure and move with amount automatically: large amounts get
reviewed/blocked at far lower probabilities than small ones.

### 9.3 Capacity constraint

Unconstrained cost minimization can route an operationally absurd share
of traffic to REVIEW. The policy is therefore derived on the Policy
split subject to **review rate ≤ 2%** and **block rate ≤ 0.5%**
(TARGETS, configurable). Implementation: a Lagrange-style multiplier on
`review_cost` (and symmetrically a block penalty) is increased until
the caps hold on the Policy split; the final multipliers are frozen
into `policy.json` with the cost parameters and a policy version. If
the caps cannot hold without destroying savings, that tension is
reported, not silently relaxed.

### 9.4 Sensitivity analysis (mandatory in the evaluation report)

Expected cost on Test recomputed across `review_cost` ∈ {$2, $5, $20},
`block_legit_cost` base ∈ {$10, $25, $50}, and prevalence reweighted to
{0.1%, 0.5%, 2%}. The deliverable is a table showing where the policy
is robust and where the invented cost parameters actually matter.

### 9.5 Reason codes

Every REVIEW/BLOCK returns up to 3 human-readable reason codes derived
from feature deviations (e.g. `AMOUNT_6X_CARD_MEDIAN`,
`VELOCITY_1H_HIGH`, `NEW_MERCHANT_FOR_CARD`, `GEO_VELOCITY_HIGH`,
`NIGHT_ONLINE_HIGH_AMOUNT`). Deterministic rules over the same features
the model consumed — cheap, no per-request SHAP, and honest about being
explanations of *signals present*, not of the model's internals.
Reviewers need actionable signals; auditors need reproducibility. Both
are served; neither is oversold.

## 10. Evaluation

### 10.1 Metrics (all on the untouched Test split, frozen pipeline)

- **Ranking:** PR-AUC (with prevalence stated as the no-skill baseline),
  ROC-AUC secondary.
- **Operating points:** Recall @ FPR ∈ {0.1%, 0.5%, 1%}; precision and
  recall at the policy's actual alert rate; review/block/approve rates.
- **Calibration:** Brier, ECE, reliability curve (§8).
- **Money:** expected cost per 10k transactions for (a) approve-all,
  (b) rules baseline, (c) ML @ 0.50 threshold, (d) ML + expected-cost
  policy. Savings claimed only as (d) vs. the best of (a)–(c).
- **Uncertainty:** cluster bootstrap by `card_token` (resampling cards,
  not rows — rows from one card are correlated) for PR-AUC and cost
  difference CIs. A savings number without a CI is not reported.
- **Latency:** §12.

### 10.2 Slices

Performance and decision rates by amount band, channel, category,
night/day, history depth (cold vs. warm card), seen vs. unseen
merchant. A model that wins on average by sacrificing one slice
(e.g. blocking most legitimate night-time online purchases) must be
visible in the report.

### 10.3 Prevalence realism

Headline metrics at dataset prevalence (~0.5%), plus the §9.4
reweighted sensitivity. The report must state plainly what happens to
precision and review load if true prevalence is 0.1%.

### 10.4 Cold-start simulation

Because Sparkov's ~1,000 cards all have long histories, cold start is
simulated by truncating history (score test transactions with only
their first N prior transactions visible, N ∈ {0, 5, 20}) and reporting
PR-AUC/cost degradation. Production always has new cards; the PRD
refuses to pretend otherwise.

## 11. Leakage guardrails and tests

Leakage is treated as a defect class with dedicated tests, all in CI:

1. **Future-invariance:** appending/modifying future transactions (or
   shuffling future labels) does not change any earlier row's features.
2. **Split ordering:** max timestamp per split strictly increasing.
3. **Fit-scope:** encoders/scalers/imputers/calibrator/policy assert
   they were fit on their designated split only (fit timestamps recorded
   in artifact metadata and checked).
4. **Current-row exclusion:** a transaction's own amount/merchant never
   appears in its velocity/novelty features (rolling windows are
   left-closed; novelty checks prior rows only).
5. **Label-lag:** label-derived aggregates (if enabled) ignore labels
   younger than the lag.
6. **Parity:** offline vs. online feature equality (§6.3).
7. **Determinism:** same seed + same fixture → identical features and
   identical trained-model predictions on a golden set.

Plus standard coverage: policy arithmetic unit tests with hand-computed
expected costs (including the $10 vs. $500 break-even behaviour),
calibration metrics on synthetic known-probability data, API contract
tests (§13), idempotency, degraded modes, unknown-category handling.


## 12. Serving architecture and latency budget

```text
Client / Stream Simulator
        │ HTTPS  POST /v1/score   (API key, idempotency key)
        ▼
┌──────────────────────────────────────────────────┐
│ Docker container (Render web service)            │
│  Uvicorn + FastAPI                               │
│   ├─ Pydantic validation (strict schema)         │
│   ├─ History lookup ──────────────┐              │
│   ├─ Feature computation (shared) │              │
│   ├─ LightGBM model (in memory,   │              │
│   │   loaded once at lifespan,    │              │
│   │   checksum-verified)          │              │
│   ├─ Calibrator + cost policy     │              │
│   ├─ Reason codes                 │              │
│   └─ Async audit writer (bounded  │              │
│       queue → outbox)             │              │
└───────────────────────────────────┼──────────────┘
                                    ▼
                    ┌───────────────────────────────┐
                    │ PostgreSQL                    │
                    │  transaction_history (indexed)│
                    │  audit_log                    │
                    │  chargeback_labels (delayed)  │
                    └───────────────────────────────┘
```

Latency budget, **server-side, local container, 20 req/s sustained**
(TARGETS to be measured by the simulator change, not claimed):

| Stage | P99 budget |
|---|---|
| Validation + auth | 2 ms |
| History lookup (indexed, pooled) | 15 ms |
| Feature computation | 5 ms |
| Model predict + calibration + policy | 10 ms |
| Audit enqueue (async; write off-path) | 1 ms |
| **Total server-side P99** | **< 50 ms** |

End-to-end latency to the deployed Render URL (network + cold starts on
free/starter tiers) is measured and reported **separately**. Conflating
the two numbers is how portfolio latency claims become fiction; this
PRD forbids it in the README.

Workers: start with 2 Uvicorn workers; each loads its own model copy
(memory noted), DB pool sized per worker. If load testing shows the
history query dominating, the documented next step is a Redis
recent-history cache — only with parity tests extended to the cache
path.

## 13. API contract

### 13.1 `POST /v1/score`

Headers: `X-API-Key` (required), `Idempotency-Key` (defaults to
`transaction_id`).

Request — only authorization-time facts; no client-computed features:

```json
{
  "transaction_id": "txn_984210",
  "card_token": "ct_9f2…(HMAC, never a PAN)",
  "timestamp": "2020-11-14T02:13:00Z",
  "amount": 485.50,
  "currency": "USD",
  "merchant_id": "m_electronics_114",
  "merchant_category": "shopping_net",
  "merchant_lat": 40.71,
  "merchant_long": -74.00
}
```

Response `200`:

```json
{
  "transaction_id": "txn_984210",
  "fraud_probability": 0.8421,
  "decision": "BLOCK",
  "risk_tier": "HIGH",
  "reason_codes": ["AMOUNT_6X_CARD_MEDIAN", "VELOCITY_1H_HIGH", "NEW_MERCHANT_FOR_CARD"],
  "model_version": "lgbm-2026.12.23-1",
  "policy_version": "cost-v1",
  "feature_schema_version": "fs-1",
  "degraded": false,
  "inference_ms": 8.4
}
```

Semantics:

- **Idempotent:** a repeated `transaction_id` returns the stored
  decision (same probability/decision), never re-scores, never
  double-appends to history.
- **Validation:** negative/zero amount, missing required fields,
  malformed timestamp, amount above a configured ceiling → `422` with
  structured errors; the worker never crashes on bad input. Unknown
  `merchant_category` is **not** a 422 — it maps to `__unknown__`
  (new merchants/categories appear daily in production; rejecting them
  would be an availability bug). Missing merchant coordinates →
  geo features NaN + missing flag, still scored.
- **Auth/rate limit:** API key required on all `/v1/*` (including
  metrics — decision-rate stats are commercially sensitive); per-key
  rate limit with `429` + `Retry-After`.
- **History append:** after a successful decision the transaction is
  appended to `transaction_history` (it becomes prior history for the
  next transaction). Blocked transactions are appended with their
  decision flag; whether blocked attempts count toward velocity is a
  documented policy choice (default: yes for count velocity — repeated
  blocked attempts are a strong signal — flagged so features can
  distinguish).

### 13.2 Health: liveness vs. readiness (the v1 hole, closed)

- `GET /health/live` — process is up. Never depends on DB/model.
- `GET /health/ready` — model loaded + checksum verified + history DB
  reachable. This is the load-balancer/Render health check.
- `GET /health` — alias of readiness, kept for the original contract.
- A DB outage therefore fails readiness (traffic drains) without the
  liveness probe killing otherwise-healthy processes in a restart loop.

### 13.3 Degraded modes (decided in advance, not improvised)

| Failure | Behaviour |
|---|---|
| Model artifact missing/corrupt at startup | Readiness fails; service does not accept traffic. No silent fallback model. |
| History store unavailable mid-traffic | Score with transaction-only features (history features NaN + cold-start flags, which the model was trained to handle), set `degraded: true`, and **floor the decision at REVIEW for amount ≥ $200**. Never silently approve large transactions blind. |
| Audit DB unavailable | Scoring continues; audit records go to a bounded in-process queue + on-disk outbox, flushed on recovery; queue depth and dropped-record counter exposed in metrics. Audit loss is alarmed, never silent. If the queue saturates, BLOCK/REVIEW records are prioritized over APPROVE records. |
| Clock skew / future timestamp | Timestamp > 5 min in the future → `422`. (Velocity features are meaningless against a lying clock.) |

Fail-open vs. fail-closed is thus explicit and amount-dependent, which
is the only defensible answer: fail-closed (REVIEW) where money at risk
is large, fail-open-with-flags where it is small.

### 13.4 Metrics endpoints

- `GET /v1/metrics/summary` (auth): scored count, approve/review/block
  rates, degraded rate, latency P50/P95/P99, audit queue depth.
- `GET /v1/metrics/drift` (auth): PSI of score distribution and top
  features vs. training reference window, decision-rate drift, with
  thresholds (§14). Prometheus exposition is optional stretch, not v1.

## 14. Monitoring, delayed labels, and model lifecycle

- **Drift:** PSI on score + top-10 features computed over rolling
  windows vs. the training reference; PSI > 0.1 warn, > 0.2 alarm
  (conventional thresholds, labelled as such). Decision-rate and
  review-queue load tracked alongside — a drift alarm nobody can act
  on is noise, so each alarm maps to a documented action (inspect
  slices → recalibrate → retrain).
- **Delayed labels:** `chargeback_labels` table keyed by
  `transaction_id`, populated when labels "arrive" (in the simulator,
  after a simulated 45-day delay). Offline evaluation joins audit log
  to matured labels only. The README and simulator output must never
  call replay precision/recall "live" performance.
- **Champion/challenger:** a candidate model can shadow-score (compute
  and log its probability/decision without affecting the response)
  before promotion. Promotion gate — all must hold on Policy/Test
  protocol: expected cost better than champion with CI excluding 0
  (or non-inferior within a pre-set margin + better calibration),
  ECE within §8 gate, P99 latency within budget, parity + leakage
  tests green. Promotion happens **only** through the gate function;
  there is no manual "just deploy this file" path (lesson carried over
  from the defect-detection registry bypasses).
- **Artifact integrity:** model + calibrator + policy + metadata are a
  versioned bundle with SHA-256 checksums verified at load. joblib/
  pickle is only ever loaded from this trusted, checksum-pinned bundle
  — never from user input or an unverified path. Metadata records:
  model/policy/feature-schema versions, data hash, git SHA, split cuts,
  cost parameters, library versions, training timestamp.
- **Rollback:** previous bundle retained; rollback = repoint version
  config + restart, rehearsed once and documented with timings.
- **Retraining trigger:** scheduled (monthly) or drift alarm; always
  the full §5–§9 protocol on fresh chronological splits, never
  fine-tuning thresholds on test.

## 15. Security, privacy, fairness

- No PAN anywhere: `card_token` is HMAC-SHA256 under a server secret;
  raw `cc_num` exists only transiently during ingestion and is dropped.
- PII columns dropped at ingestion (§4.4); audit log stores tokens,
  amounts, decisions, reason codes, versions, latency — no names,
  addresses, or raw coordinates.
- Secrets (DB URL, API keys, HMAC secret) via environment only; `.env`
  gitignored; API keys compared in constant time.
- Fairness: gender, age (dob), name, job, and fine geography (zip/city)
  are excluded features. Remaining proxy risk (category, geo-distance)
  is acknowledged; slice reporting (§10.2) is the monitoring mechanism.
  This is a synthetic-data portfolio system — the point is demonstrating
  the exclusion discipline, not claiming regulatory compliance.
- Deletion: audit/history rows deletable by `card_token` (GDPR-style
  erasure path exists and is tested), with the tension vs. audit
  retention documented.

## 16. Deployment and CI/CD

- **Docker:** `python:3.11-slim`, multi-stage or slim single stage,
  non-root user, `requirements-prod.txt` only (no Jupyter/plotting in
  the serving image), model bundle baked in or mounted with checksum
  verification at startup (baked-in default for Render simplicity;
  trade-off documented).
- **Render:** Docker web service + managed Postgres; health check path
  `/health/ready`; env vars per §15; auto-deploy only after CI passes.
  Free-tier cold starts are documented in the README next to any live
  URL, with the local latency numbers as the headline claim.
- **CI (GitHub Actions, every push):** `ruff check`, `pytest` (unit +
  leakage + parity + API contract, all on the synthetic fixture),
  `docker build`. A training smoke run on the fixture (tiny, seeded)
  verifies the pipeline end-to-end without Kaggle data.
- **CD:** merge to `main` → CI green → Render deploy → smoke checks
  (`/health/ready`, one scored fixture transaction, metrics endpoint).
  Model promotion is a separate, gated action (§14), never a side
  effect of a code deploy.

## 17. Repository structure and OpenSpec change queue

```text
fraudguard/
├── PRD.md                  ← this document
├── README.md               ← product page + measured results (later)
├── openspec/               ← project.md, config.yaml, changes/, specs/
├── src/fraudguard/
│   ├── data/               ← ingestion, schema, synthetic fixture
│   ├── features/           ← shared offline/online feature definitions
│   ├── training/           ← train, calibrate, policy derivation
│   ├── evaluation/         ← metrics, bootstrap, slices, report
│   ├── policy/             ← expected-cost decision + reason codes
│   └── api/                ← FastAPI app, schemas, db, audit writer
├── scripts/                ← download_data, train, simulate_stream
├── tests/                  ← unit, leakage, parity, api, policy
├── notebooks/              ← EDA (exploration only; no logic lives here)
├── artifacts/              ← gitignored model bundles
└── data/                   ← gitignored raw/processed; README with hashes
```

Implementation proceeds **one OpenSpec change at a time, proposal
before code**, each with acceptance gates. Queue:

| # | Change | Delivers | Gate |
|---|---|---|---|
| 1 | `data-ingestion-and-splits` | Schema, synthetic fixture, Sparkov ingestion + hashing, 5-way chronological splits, leakage test scaffolding | Split-ordering + future-invariance tests green on fixture |
| 2 | `point-in-time-features` | Shared offline/online features, history store schema | Parity test green; leakage tests extended |
| 3 | `training-and-calibration` | Rules/LogReg/LightGBM, SMOTE ablation, calibration | Tune/Calibrate metrics reported; ECE gate evaluated |
| 4 | `cost-policy-and-evaluation` | Expected-cost policy + caps, full test evaluation report | Cost vs. baselines with CIs; sensitivity tables |
| 5 | `scoring-api` | FastAPI service, auth, idempotency, degraded modes, audit | API contract + degraded-mode tests green |
| 6 | `simulator-and-load-test` | Stream replay with history seeding, latency report | 1,000+ replay, 0% 5xx, P99 measured vs. budget |
| 7 | `deployment-and-monitoring` | Docker, CI/CD, Render, drift endpoints, promotion gate, README results | Live smoke checks; README numbers all measured |

No change starts before the previous change's gate is reported and the
next proposal is approved. Scope additions (Redis cache, Prometheus,
XGBoost, sequence model) require a PRD amendment, not silent inclusion.


## 18. Review-response map

How this PRD answers each criticism from the 2026-12-22 review:

| Criticism | Answer |
|---|---|
| Client supplies velocity features; trust boundary / training-serving skew | §6.1 server-side computation from history store; §6.3 parity test; §6.4 simulator seeding/append order |
| Global thresholds contradict amount-dependent FN cost | §9.1–9.2 expected-cost policy, amount-aware by construction; §9.3 review/block caps |
| No calibration; SMOTE/class-weight distort probabilities | §8 dedicated calibrate split, Brier/ECE/reliability, promotion gate; §7.1 SMOTE demoted to ablation with stated prior |
| Validation reused for tuning + thresholds | §5 five splits: train/tune/calibrate/policy/test |
| Recall @ 1% FPR misleading at real prevalence | §4.1 Sparkov ~0.5% prevalence; §10.3 prevalence sensitivity; precision at alert rate |
| Dataset "either/or", unverified | §4.1 one dataset decided with reasons; §4.2 verification + hashing at ingestion; §4.3 limitations stated |
| Sync DB write vs. P99; health check kills scoring | §12 async audit + latency budget; §13.2 liveness vs. readiness; §13.3 degraded modes |
| P99 claim conflates local vs. deployed | §12 separate numbers, README rule |
| No idempotency, metrics unauthenticated, unknown category 422 | §13.1 all three fixed |
| joblib committed to git, no artifact integrity | §14 versioned checksum-verified bundle, metadata, gated promotion, rollback |
| No drift / delayed-label story; "live" precision/recall is fantasy | §14 drift PSI, chargeback label table, matured-label evaluation; simulator labelled offline replay |
| Generic model zoo; overlaps existing portfolio | §1.1 differentiation bar; §7.1 hypothesis-driven progression incl. rules baseline; RF/XGBoost demoted to optional |
| No reason codes for reviewers | §9.5 deterministic reason codes |
| Cold start ignored (1,000 cards) | §6.2 history-depth features; §10.4 truncation simulation |
| Cost parameters invented | §9.2 labelled assumptions; §9.4 mandatory sensitivity analysis |

## 19. Definition of done

The project is **not complete** until every item is verified with
evidence (test output, report, or measured number — not assertion):

**Data & leakage**
- [ ] Sparkov ingested; row counts, fraud rate, date range, schema, and
      SHA-256 hashes recorded in `data/README.md`; license checked.
- [ ] EDA notebook documents imbalance, missingness, top fraud signals,
      and at least one simulator-artifact check.
- [ ] Five chronological splits verified by test; test untouched until
      the frozen evaluation.
- [ ] Leakage test suite (§11) green in CI on the synthetic fixture.

**Features**
- [ ] Offline/online parity test green.
- [ ] History store schema + indexes in place; simulator seeds and
      appends in timestamp order.

**Model, calibration, policy**
- [ ] Rules, LogReg, LightGBM compared on Tune; SMOTE ablation reported
      whatever the outcome.
- [ ] Calibration fitted on Calibrate split; Brier/ECE/reliability
      reported on Test; gate verdict stated.
- [ ] Expected-cost policy derived on Policy split under review/block
      caps; multipliers and cost parameters frozen in `policy.json`.
- [ ] Test evaluation: PR-AUC, Recall @ FPR points, precision at alert
      rate, cost per 10k vs. all baselines with cluster-bootstrap CIs,
      slices, cold-start degradation, sensitivity tables.

**API & serving**
- [ ] `POST /v1/score` contract, idempotency, auth, rate limit, unknown
      category, degraded modes — all covered by passing tests.
- [ ] Audit log persists every decision with versions; async writer +
      outbox behaviour tested under simulated DB outage.
- [ ] Simulator replays ≥ 1,000 test transactions: 0% 5xx, P50/P95/P99
      server-side latency measured against the §12 budget.

**Deployment & portfolio**
- [ ] Docker image builds (slim, non-root); CI green (ruff, pytest,
      docker build, training smoke on fixture).
- [ ] Deployed URL smoke-verified, or deployment explicitly deferred
      with the reason recorded — no dead link in the README.
- [ ] README: architecture diagram, model comparison, calibration
      result, cost-savings table with CIs, latency (local vs. deployed,
      labelled), exact run commands, honest limitations (§4.3).
- [ ] Author can explain without notes: why PR-AUC over accuracy, how
      SMOTE leakage and feature leakage were prevented, why calibration
      precedes cost policy, the $10-vs-$500 break-even, fail-open vs.
      fail-closed, and what delayed labels do to "live" metrics.

## 20. Risks and threats to validity

- **Synthetic-data overclaim.** Mitigated by §4.3 language everywhere
  numbers appear; README leads with "simulated data".
- **Simulator-pattern memorization.** 1,000 cards / 800 merchants;
  card identity excluded, cold-start simulated, cluster bootstrap by
  card. Residual risk remains and is stated.
- **Cost-parameter fiction.** Defaults are assumptions; sensitivity
  analysis (§9.4) bounds their influence; no savings claim is made at
  a single parameter point.
- **Scope creep.** The change queue (§17) is the scope. Redis,
  Prometheus, XGBoost, sequence models, frontend: PRD amendment or
  they don't happen.
- **Time.** This is the fourth substantial project in the portfolio.
  Each change is independently shippable/reportable, so stopping after
  Change 4 still leaves a defensible ML artifact (features +
  calibration + policy + evaluation) even without deployment.
- **Dataset access.** Resolved 2026-12-23: CC0 dataset acquired from
  a public mirror and checksum-verified against the canonical Kaggle
  hashes (§4.2); files present in `data/raw/`. Residual risk is only
  re-download integrity, covered by mandatory checksum verification.

## 21. Open decisions for the author

Recommendations are the defaults already written into this PRD;
overriding any of them is a one-line PRD amendment before the relevant
change starts.

1. **Dataset:** Sparkov as primary (§4.1). ~~Needs the author's Kaggle
   download~~ — resolved 2026-12-23, downloaded from a CC0 mirror and
   checksum-verified (§4.2); no author action needed.
2. **Cost defaults:** §9.2 table. Accept as sensitivity-tested
   assumptions, or supply preferred values.
3. **Review/block caps:** 2% / 0.5% (§9.3).
4. **Deployment target:** Render + managed Postgres (§16), or defer
   deployment and present local container + simulator evidence.
5. **Repo visibility:** local-only until README results exist (no
   public repo with target numbers dressed as results); push only via
   a fresh transient token, per established practice.
