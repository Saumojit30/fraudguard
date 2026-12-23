# FraudGuard — Real-Time Credit Card Fraud Scoring Service

Leakage-free fraud scoring: point-in-time velocity features computed
server-side, calibrated probabilities, and amount-aware expected-cost
decisions (APPROVE / REVIEW / BLOCK) under a review-capacity cap,
served by a containerized FastAPI service with audit logging, drift
monitoring, and a stream-replay simulator.

**Status:** PRD + OpenSpec setup. No code yet — implementation follows
the OpenSpec change queue, one approved change at a time.

- Product requirements: [PRD.md](PRD.md)
- OpenSpec context and conventions: [openspec/project.md](openspec/project.md)
- First proposed change: [openspec/changes/data-ingestion-and-splits/](openspec/changes/data-ingestion-and-splits/)
