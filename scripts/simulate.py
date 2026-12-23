"""Stream simulator: correctness replay + stepped-rate load test.

Usage: .venv/bin/python scripts/simulate.py [--quick]

Replays test-split transactions through the real HTTP API against
fresh copies of the seeded DB. Writes artifacts/load_test_report
.json/.md. Replay metrics are labelled replay, never live.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fraudguard.models.artifacts import load_bundle
from fraudguard.policy.costs import CostParams, Multipliers, decide
from fraudguard.simulator import (
    Pacer,
    ReplayResult,
    RunSummary,
    delayed_label_evaluation,
)

ROOT = Path(__file__).resolve().parent.parent
API_KEY = "simulator-key"
BUNDLE = "artifacts/candidate-20261223T014011-a5b1bb5a"


def load_test_rows(n: int) -> pd.DataFrame:
    feats = pd.read_parquet(
        ROOT / "data/processed/features.parquet",
        columns=["transaction_id", "split"],
    )
    canonical = pd.read_parquet(ROOT / "data/processed/transactions.parquet")
    df = canonical.merge(feats, on="transaction_id", how="left")
    test = df[df["split"] == "test"].sort_values(["timestamp", "transaction_id"])
    return test.head(n).reset_index(drop=True)


def payload(row: pd.Series) -> dict[str, object]:
    return {
        "transaction_id": str(row.transaction_id),
        "card_token": str(row.card_token),
        "timestamp": pd.Timestamp(row.timestamp).isoformat(),
        "amount": float(row.amount),
        "currency": "USD",
        "merchant_id": str(row.merchant_id),
        "merchant_category": str(row.merchant_category),
        "merchant_lat": float(row.merch_lat),
        "merchant_long": float(row.merch_long),
    }


class Server:
    def __init__(self, db_path: Path, workers: int = 1, port: int = 8123) -> None:
        self.port = port
        env = {
            **os.environ,
            "PYTHONPATH": str(ROOT / "src"),
            "NO_PROXY": "localhost,127.0.0.1",
            "no_proxy": "localhost,127.0.0.1",
            "FRAUDGUARD_API_KEY": API_KEY,
            "FRAUDGUARD_BUNDLE_DIR": str(ROOT / BUNDLE),
            "FRAUDGUARD_POLICY_PATH": str(ROOT / "artifacts/policy.json"),
            "FRAUDGUARD_DB_PATH": str(db_path),
            "FRAUDGUARD_RATE_LIMIT_RPS": "1000",
        }
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "fraudguard.api.app:make_app",
             "--factory", "--host", "127.0.0.1", "--port", str(port),
             "--workers", str(workers), "--log-level", "warning"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    def wait_ready(self, timeout: float = 60) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = httpx.get(
                    f"http://127.0.0.1:{self.port}/health/ready", timeout=2,
                    trust_env=False,
                )
                if r.status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.5)
        raise RuntimeError("server did not become ready")

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()


async def replay(
    rows: pd.DataFrame, port: int, rate: float | None, concurrency: int
) -> list[ReplayResult]:
    pacer = Pacer(rate) if rate else None
    semaphore = asyncio.Semaphore(concurrency)
    results: list[ReplayResult] = []

    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=60,
        headers={"X-API-Key": API_KEY},
        limits=httpx.Limits(max_connections=concurrency + 4),
    ) as client:

        async def one(row: pd.Series) -> None:
            if pacer:
                await pacer.wait()
            async with semaphore:
                start = time.perf_counter()
                try:
                    r = await client.post("/v1/score", json=payload(row))
                    status, body = r.status_code, r.json() if r.status_code == 200 else {}
                except Exception:
                    status, body = 0, {}
                client_ms = (time.perf_counter() - start) * 1000
            results.append(
                ReplayResult(
                    transaction_id=str(row.transaction_id),
                    timestamp=pd.Timestamp(row.timestamp),
                    amount=float(row.amount),
                    label=int(row.is_fraud),
                    status=status,
                    client_ms=client_ms,
                    server_ms=body.get("inference_ms"),
                    decision=body.get("decision"),
                    probability=body.get("fraud_probability"),
                    degraded=bool(body.get("degraded", False)),
                )
            )

        if concurrency == 1:
            for _, row in rows.iterrows():
                await one(row)
        else:
            await asyncio.gather(*(one(row) for _, row in rows.iterrows()))
    return results


def fresh_db(tag: str) -> Path:
    src = ROOT / "artifacts/fraudguard.db"
    dst = ROOT / f"artifacts/sim_{tag}.db"
    for suffix in ("", "-wal", "-shm"):
        Path(str(dst) + suffix).unlink(missing_ok=True)
    shutil.copy(src, dst)
    return dst


def offline_reference(rows: pd.DataFrame) -> dict[str, tuple[float, str]]:
    feats = pd.read_parquet(ROOT / "data/processed/features.parquet")
    feats = feats[feats["transaction_id"].isin(set(rows["transaction_id"]))]
    feats = feats.set_index("transaction_id").loc[rows["transaction_id"]].reset_index()
    model, calibrator, _ = load_bundle(ROOT / BUNDLE)
    policy = json.loads((ROOT / "artifacts/policy.json").read_text())
    params, mult = CostParams(**policy["cost_params"]), Multipliers(**policy["multipliers"])
    p = np.asarray(calibrator.predict(model.predict_score(feats)), dtype=float)
    decisions = decide(p, rows["amount"].to_numpy(dtype=float), params, mult)
    return {
        str(tid): (float(pi), str(d))
        for tid, pi, d in zip(rows["transaction_id"], p, decisions, strict=True)
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true",
                        help="smaller runs for a smoke check")
    args = parser.parse_args()
    n_correct = 200 if args.quick else 2000
    n_load = 200 if args.quick else 2000
    rates = [20.0] if args.quick else [5.0, 10.0, 20.0, 40.0]

    rows = load_test_rows(max(n_correct, n_load))
    report: dict[str, object] = {
        "machine": "1.5 shared CPUs, ~7.8GiB RAM (local container)",
        "bundle": BUNDLE,
    }

    # --- correctness replay (sequential) ---
    print(f"Correctness replay: {n_correct} rows sequential...")
    server = Server(fresh_db("correctness"), workers=1)
    try:
        server.wait_ready()
        start = time.time()
        results = asyncio.run(replay(rows.head(n_correct), server.port, None, 1))
        duration = time.time() - start
    finally:
        server.stop()
    reference = offline_reference(rows.head(n_correct))
    divergences = []
    for r in results:
        ref_p, ref_d = reference[r.transaction_id]
        if r.decision != ref_d:
            divergences.append({
                "transaction_id": r.transaction_id,
                "api_probability": r.probability, "offline_probability": ref_p,
                "api_decision": r.decision, "offline_decision": ref_d,
            })
    agreement = 1 - len(divergences) / max(len(results), 1)
    summary = RunSummary(0, 1, len(results), duration, results).to_dict()
    report["correctness"] = {
        **summary, "decision_agreement": agreement,
        "divergences": divergences[:20],
        "delayed_label_replay": delayed_label_evaluation(
            results, CostParams(),
            as_of=rows["timestamp"].max() + pd.Timedelta(days=46),
        ),
    }
    print(f"  agreement {agreement:.4f}, divergences {len(divergences)}, "
          f"client p50 {summary['client_ms']['p50']:.1f}ms")

    # --- load replay (stepped rates; 10k rows total across runs) ---
    load_runs = []
    for rate in rates:
        for workers in ([1, 2] if rate == 20.0 and not args.quick else [1]):
            print(f"Load: {n_load} rows @ {rate} req/s, workers={workers}...")
            server = Server(fresh_db(f"load{int(rate)}w{workers}"), workers=workers)
            try:
                server.wait_ready()
                start = time.time()
                results = asyncio.run(
                    replay(rows.head(n_load), server.port, rate, concurrency=32)
                )
                duration = time.time() - start
            finally:
                server.stop()
            run = RunSummary(rate, workers, len(results), duration, results).to_dict()
            load_runs.append(run)
            print(f"  achieved {run['achieved_rate_rps']} req/s, "
                  f"client p99 {run['client_ms']['p99']:.1f}ms, "
                  f"server p99 {run['server_ms']['p99']:.1f}ms, errors {run['errors']}")
    report["load_runs"] = load_runs

    at20 = [r for r in load_runs if r["target_rate_rps"] == 20.0]
    best20 = min(at20, key=lambda r: r["server_ms"]["p99"]) if at20 else None
    report["target"] = {
        "target": "server-side P99 < 50ms at 20 req/s sustained (PRD §12)",
        "best_20rps_server_p99_ms": best20["server_ms"]["p99"] if best20 else None,
        "pass": bool(best20 and best20["server_ms"]["p99"] < 50),
        "machine_context": report["machine"],
    }

    out_json = ROOT / "artifacts/load_test_report.json"
    out_json.write_text(json.dumps(report, indent=2, default=str) + "\n")
    md = [
        "# FraudGuard load test report (Change 6)",
        "",
        f"Machine: {report['machine']}. Bundle `{BUNDLE}`.",
        "",
        f"Correctness replay: {n_correct} sequential rows, decision "
        f"agreement {agreement:.2%} vs offline frozen pipeline.",
        "",
        "| Target req/s | Workers | Achieved | Client P50/P95/P99 ms | "
        "Server P50/P95/P99 ms | Errors |",
        "|---|---|---|---|---|---|",
    ]
    for run in load_runs:
        c, s = run["client_ms"], run["server_ms"]
        md.append(
            f"| {run['target_rate_rps']} | {run['workers']} | "
            f"{run['achieved_rate_rps']} | {c['p50']:.1f}/{c['p95']:.1f}/{c['p99']:.1f} | "
            f"{s['p50']:.1f}/{s['p95']:.1f}/{s['p99']:.1f} | {run['errors']} |"
        )
    md += [
        "",
        f"Target verdict: {report['target']['target']} — "
        f"{'PASS' if report['target']['pass'] else 'FAIL'} "
        f"(best 20 req/s server P99 "
        f"{report['target']['best_20rps_server_p99_ms']:.1f} ms on this machine).",
        "",
        "Delayed-label replay metrics in load_test_report.json "
        "(replay, not live performance).",
    ]
    (ROOT / "artifacts/load_test_report.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
