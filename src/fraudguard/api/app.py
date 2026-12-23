"""FastAPI scoring service (PRD §13).

Trust boundary: clients send authorization-time facts only; every
history feature is computed server-side. Degraded modes are
decided in advance, not improvised (design.md).
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from fraudguard.api.stores import ApiStore, AuditSink, AuditWriter, SqliteAuditSink
from fraudguard.features.definitions import (
    FEATURE_SCHEMA_VERSION,
    TransactionRequest,
    compute_features,
)
from fraudguard.features.history import CardSummary, SqliteHistoryStore
from fraudguard.models.artifacts import ArtifactError, load_bundle
from fraudguard.monitoring import DriftMonitor
from fraudguard.policy.costs import APPROVE, REVIEW, CostParams, Multipliers, decide
from fraudguard.policy.reasons import reason_codes

KNOWN_CATEGORIES = frozenset({
    "entertainment", "food_dining", "gas_transport", "grocery_net",
    "grocery_pos", "health_fitness", "home", "kids_pets", "misc_net",
    "misc_pos", "personal_care", "shopping_net", "shopping_pos", "travel",
})
UNKNOWN_CATEGORY = "__unknown__"
DEGRADED_REVIEW_FLOOR_AMOUNT = 200.0


@dataclass
class ApiConfig:
    api_key: str
    bundle_dir: str
    policy_path: str
    db_path: str = "artifacts/fraudguard.db"
    outbox_path: str = "artifacts/audit_outbox.jsonl"
    amount_ceiling: float = 100_000.0
    rate_limit_rps: float = 100.0
    database_url: str | None = None
    challenger_bundle_dir: str | None = None
    drift_reference_path: str | None = None

    @classmethod
    def from_env(cls) -> ApiConfig:
        key = os.environ.get("FRAUDGUARD_API_KEY")
        if not key:
            raise RuntimeError("FRAUDGUARD_API_KEY is required (no default key)")
        bundle_dir = os.environ.get("FRAUDGUARD_BUNDLE_DIR", "artifacts/candidate")
        policy_path = os.environ.get("FRAUDGUARD_POLICY_PATH", "artifacts/policy.json")
        pointer = os.environ.get("FRAUDGUARD_SERVING_POINTER")
        if pointer and Path(pointer).exists():
            # Promotion gate output wins over raw env paths: the
            # pointer is only ever written by scripts/promote.py.
            serving = json.loads(Path(pointer).read_text())
            bundle_dir = serving["bundle_dir"]
            policy_path = serving["policy_path"]
        return cls(
            api_key=key,
            bundle_dir=bundle_dir,
            policy_path=policy_path,
            db_path=os.environ.get("FRAUDGUARD_DB_PATH", "artifacts/fraudguard.db"),
            amount_ceiling=float(os.environ.get("FRAUDGUARD_AMOUNT_CEILING", "100000")),
            rate_limit_rps=float(os.environ.get("FRAUDGUARD_RATE_LIMIT_RPS", "100")),
            database_url=os.environ.get("FRAUDGUARD_DATABASE_URL"),
            challenger_bundle_dir=os.environ.get("FRAUDGUARD_CHALLENGER_BUNDLE_DIR"),
            drift_reference_path=os.environ.get(
                "FRAUDGUARD_DRIFT_REFERENCE", "artifacts/drift_reference.json"
            ),
        )


class ScoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: str = Field(min_length=1)
    card_token: str = Field(min_length=1)
    timestamp: datetime
    amount: float = Field(gt=0)
    currency: str = "USD"
    merchant_id: str = Field(min_length=1)
    merchant_category: str = Field(min_length=1)
    merchant_lat: float | None = None
    merchant_long: float | None = None

    @field_validator("currency")
    @classmethod
    def _usd_only(cls, v: str) -> str:
        if v != "USD":
            raise ValueError("only USD is supported (model trained on USD amounts)")
        return v


class RateLimiter:
    """In-process token bucket per API key."""

    def __init__(self, rps: float) -> None:
        self.rps = rps
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, float]:
        now = time.monotonic()
        with self._lock:
            tokens, last = self._buckets.get(key, (self.rps, now))
            tokens = min(self.rps, tokens + (now - last) * self.rps)
            if tokens >= 1:
                self._buckets[key] = (tokens - 1, now)
                return True, 0.0
            self._buckets[key] = (tokens, now)
            return False, (1 - tokens) / self.rps


@dataclass
class Metrics:
    scored: int = 0
    degraded: int = 0
    decisions: dict[str, int] = field(default_factory=dict)
    latencies_ms: list[float] = field(default_factory=list)

    def record(self, decision: str, degraded: bool, ms: float) -> None:
        self.scored += 1
        self.degraded += int(degraded)
        self.decisions[decision] = self.decisions.get(decision, 0) + 1
        self.latencies_ms.append(ms)
        if len(self.latencies_ms) > 10_000:
            self.latencies_ms = self.latencies_ms[-10_000:]


def risk_tier(p: float) -> str:
    if p < 0.01:
        return "LOW"
    if p < 0.10:
        return "MEDIUM"
    if p < 0.50:
        return "HIGH"
    return "CRITICAL"


def create_app(
    config: ApiConfig,
    history_store: Any = None,
    audit_sink: AuditSink | None = None,
) -> FastAPI:
    app = FastAPI(title="FraudGuard scoring API", version="1.0")
    state: dict[str, Any] = {"ready": False, "error": None}
    metrics = Metrics()
    limiter = RateLimiter(config.rate_limit_rps)

    if config.database_url:
        from fraudguard.postgres_stores import (
            PostgresApiStore,
            PostgresAuditSink,
            PostgresHistoryStore,
        )

        api_store: Any = PostgresApiStore(config.database_url)
        history = history_store or PostgresHistoryStore(config.database_url)
        default_sink: Any = PostgresAuditSink(config.database_url)
    else:
        Path(config.db_path).parent.mkdir(parents=True, exist_ok=True)
        api_store = ApiStore(config.db_path)
        history = history_store or SqliteHistoryStore(config.db_path)
        default_sink = SqliteAuditSink(config.db_path)
    audit = AuditWriter(audit_sink or default_sink, config.outbox_path)

    # Challenger (shadow) bundle: optional, never governs readiness.
    challenger: dict[str, Any] | None = None
    shadow = {"scored": 0, "diverged": 0, "errors": 0, "configured": False}
    if config.challenger_bundle_dir:
        shadow["configured"] = True
        try:
            c_model, c_cal, c_meta = load_bundle(config.challenger_bundle_dir)
            challenger = {"model": c_model, "calibrator": c_cal, "metadata": c_meta}
        except (ArtifactError, OSError, KeyError, ValueError):
            shadow["errors"] += 1

    drift_ref = None
    if config.drift_reference_path and Path(config.drift_reference_path).exists():
        with contextlib.suppress(OSError, ValueError):
            drift_ref = json.loads(Path(config.drift_reference_path).read_text())
    drift = DriftMonitor(drift_ref)

    try:
        model, calibrator, metadata = load_bundle(config.bundle_dir)
        policy = json.loads(Path(config.policy_path).read_text())
        params = CostParams(**policy["cost_params"])
        mult = Multipliers(**policy["multipliers"])
        state.update(
            ready=True, model=model, calibrator=calibrator,
            metadata=metadata, policy=policy, params=params, mult=mult,
        )
    except (ArtifactError, OSError, KeyError, ValueError) as exc:
        state["error"] = str(exc)

    def require_auth(x_api_key: str | None) -> None:
        if not x_api_key or not hmac.compare_digest(x_api_key, config.api_key):
            raise HTTPException(status_code=401, detail="invalid or missing API key")
        allowed, retry = limiter.allow(x_api_key)
        if not allowed:
            raise HTTPException(
                status_code=429, detail="rate limit exceeded",
                headers={"Retry-After": str(max(1, int(retry + 0.999)))},
            )

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "live"}

    @app.get("/health/ready")
    @app.get("/health")
    def ready() -> JSONResponse:
        if not state["ready"]:
            return JSONResponse(
                status_code=503,
                content={"status": "not_ready", "error": state["error"]},
            )
        try:
            api_store.ping()
        except Exception as exc:
            return JSONResponse(
                status_code=503, content={"status": "not_ready", "error": str(exc)}
            )
        return JSONResponse(content={"status": "ready"})

    @app.get("/v1/metrics/summary")
    def metrics_summary(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
        require_auth(x_api_key)
        lat = metrics.latencies_ms
        def pct(q: float) -> float:
            return float(np.percentile(lat, q)) if lat else 0.0
        return {
            "scored": metrics.scored,
            "decision_counts": metrics.decisions,
            "degraded_rate": metrics.degraded / metrics.scored if metrics.scored else 0.0,
            "latency_ms": {"p50": pct(50), "p95": pct(95), "p99": pct(99)},
            "audit_queue_depth": audit.depth,
            "audit_spilled_to_outbox": audit.spilled,
            "audit_dropped": audit.dropped,
            "shadow": {
                **shadow,
                "divergence_rate": (
                    shadow["diverged"] / shadow["scored"] if shadow["scored"] else 0.0
                ),
            },
        }

    @app.get("/v1/metrics/drift")
    def metrics_drift(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
        require_auth(x_api_key)
        return drift.report()

    @app.delete("/v1/cards/{card_token}")
    def erase_card(
        card_token: str, x_api_key: str | None = Header(default=None)
    ) -> dict[str, Any]:
        require_auth(x_api_key)
        counts = api_store.erase_card(card_token)
        return {"card_token": card_token, "deleted": counts}

    @app.post("/v1/score")
    def score(
        req: ScoreRequest,
        request: Request,
        x_api_key: str | None = Header(default=None),
    ) -> JSONResponse:
        require_auth(x_api_key)
        if not state["ready"]:
            raise HTTPException(status_code=503, detail=f"model not ready: {state['error']}")
        if req.amount > config.amount_ceiling:
            raise HTTPException(status_code=422, detail="amount above ceiling")
        ts = req.timestamp
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        if ts > datetime.now(UTC) + timedelta(minutes=5):
            raise HTTPException(status_code=422, detail="timestamp in the future")

        payload = req.model_dump(mode="json")
        request_hash = hashlib.sha256(
            json.dumps(payload, sort_keys=True).encode()
        ).hexdigest()
        existing = api_store.get_decision(req.transaction_id)
        if existing is not None:
            stored_hash, stored_response = existing
            if stored_hash != request_hash:
                raise HTTPException(
                    status_code=409,
                    detail="transaction_id already used with a different payload",
                )
            return JSONResponse(content=stored_response)

        start = time.perf_counter()
        category = (
            req.merchant_category
            if req.merchant_category in KNOWN_CATEGORIES
            else UNKNOWN_CATEGORY
        )
        degraded = False
        try:
            prior = history.prior(req.card_token, pd.Timestamp(ts), window_days=30)
            summary = history.summary(req.card_token, pd.Timestamp(ts))
            home_lat, home_long = api_store.card_home(req.card_token)
        except Exception:
            degraded = True
            prior, summary = [], CardSummary()
            home_lat, home_long = None, None

        txn = TransactionRequest(
            transaction_id=req.transaction_id,
            card_token=req.card_token,
            timestamp=pd.Timestamp(ts),
            amount=req.amount,
            merchant_id=req.merchant_id,
            merchant_category=category,
            card_lat=home_lat,
            card_long=home_long,
            merch_lat=req.merchant_lat,
            merch_long=req.merchant_long,
        )
        features = compute_features(txn, prior, summary)
        frame = pd.DataFrame([features])
        raw = state["model"].predict_score(frame)
        p = float(np.asarray(state["calibrator"].predict(raw), dtype=float)[0])
        decision = str(
            decide(np.array([p]), np.array([req.amount]), state["params"], state["mult"])[0]
        )
        if degraded and req.amount >= DEGRADED_REVIEW_FLOOR_AMOUNT and decision == APPROVE:
            decision = REVIEW
        inference_ms = (time.perf_counter() - start) * 1000

        response = {
            "transaction_id": req.transaction_id,
            "fraud_probability": p,
            "decision": decision,
            "risk_tier": risk_tier(p),
            "reason_codes": reason_codes(features, req.amount)
            if decision != APPROVE else [],
            "model_version": str(state["metadata"].get("run_id", "unknown")),
            "policy_version": str(state["policy"].get("policy_version", "unknown")),
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "degraded": degraded,
            "inference_ms": round(inference_ms, 3),
        }
        created_at = datetime.now(UTC).isoformat()
        with contextlib.suppress(Exception):
            api_store.put_decision_and_history(
                req.transaction_id, request_hash, response, created_at,
                (
                    req.transaction_id, req.card_token,
                    pd.Timestamp(ts).tz_convert("UTC").isoformat(),
                    req.amount, req.merchant_id, category,
                    req.merchant_lat, req.merchant_long, decision,
                ),
            )
        audit_event = {**response, "created_at": created_at, "request_hash": request_hash}
        if challenger is not None:
            try:
                c_raw = challenger["model"].predict_score(frame)
                c_p = float(
                    np.asarray(challenger["calibrator"].predict(c_raw), dtype=float)[0]
                )
                c_decision = str(
                    decide(
                        np.array([c_p]), np.array([req.amount]),
                        state["params"], state["mult"],
                    )[0]
                )
                shadow["scored"] += 1
                shadow["diverged"] += int(c_decision != decision)
                audit_event["shadow"] = {
                    "fraud_probability": c_p,
                    "decision": c_decision,
                    "model_version": str(
                        challenger["metadata"].get("run_id", "unknown")
                    ),
                }
            except Exception:
                shadow["errors"] += 1
        audit.enqueue(audit_event)
        drift.record({**features, "fraud_probability": p})
        metrics.record(decision, degraded, inference_ms)
        return JSONResponse(content=response)

    app.state.audit = audit
    app.state.api_store = api_store
    app.state.history = history
    return app


def make_app() -> FastAPI:
    """Uvicorn factory (multi-worker): config from environment."""
    return create_app(ApiConfig.from_env())


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(ApiConfig.from_env()), host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()
