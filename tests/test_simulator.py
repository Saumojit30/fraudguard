import asyncio
import time

import pandas as pd

from fraudguard.policy.costs import CostParams
from fraudguard.simulator import (
    Pacer,
    ReplayResult,
    delayed_label_evaluation,
    percentiles,
)


def test_pacer_enforces_rate():
    async def run():
        pacer = Pacer(50)  # 50/s -> 10 waits ~0.18s after first token
        start = time.monotonic()
        for _ in range(10):
            await pacer.wait()
        return time.monotonic() - start

    elapsed = asyncio.run(run())
    assert elapsed >= 0.15
    assert elapsed < 1.0


def test_percentiles():
    p = percentiles([float(i) for i in range(1, 101)])
    assert p["p50"] == 50.5
    assert p["p99"] > 98
    assert percentiles([])["p99"] == 0.0


def _result(days_ago_label_ts, label, decision):
    return ReplayResult(
        transaction_id="t", timestamp=pd.Timestamp(days_ago_label_ts, tz="UTC"),
        amount=100.0, label=label, status=200, client_ms=10,
        server_ms=5, decision=decision, probability=0.9,
    )


def test_delayed_labels_exclude_immature():
    results = [
        _result("2020-01-01", 1, "BLOCK"),   # mature by as_of
        _result("2020-01-01", 0, "APPROVE"),  # mature
        _result("2020-12-01", 1, "APPROVE"),  # immature at as_of
    ]
    out = delayed_label_evaluation(
        results, CostParams(), as_of=pd.Timestamp("2020-03-01", tz="UTC")
    )
    assert out["matured_rows"] == 2
    assert out["excluded_immature"] == 1
    assert out["recall_at_alert"] == 1.0
    assert "replay" in str(out["kind"])
