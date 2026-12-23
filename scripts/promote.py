"""Promotion gate CLI: the only path from candidate to serving.

Usage:
  .venv/bin/python scripts/promote.py --candidate artifacts/candidate-...
      [--champion artifacts/candidate-...] [--rollback]

Writes artifacts/serving.json only if every gate check passes
(checksums, calibrate ECE, policy-split cost non-inferiority,
caps). Test split is never read.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fraudguard.promotion import promote, rollback


def load_split(data_dir: Path, split: str) -> pd.DataFrame:
    return pd.read_parquet(
        data_dir / "features.parquet", filters=[("split", "==", split)]
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate")
    ap.add_argument("--champion")
    ap.add_argument("--policy", default="artifacts/policy.json")
    ap.add_argument("--pointer", default="artifacts/serving.json")
    ap.add_argument("--data-dir", default="data/processed")
    ap.add_argument("--rollback", action="store_true")
    args = ap.parse_args()

    if args.rollback:
        restored = rollback(args.pointer)
        print(f"rolled back to {restored['bundle_dir']}")
        return 0
    if not args.candidate:
        ap.error("--candidate is required unless --rollback")

    data_dir = Path(args.data_dir)
    result = promote(
        args.candidate,
        args.policy,
        args.pointer,
        load_split(data_dir, "calibrate"),
        load_split(data_dir, "policy"),
        champion_dir=args.champion,
    )
    print(json.dumps(result.checks, indent=2, default=str))
    if not result.passed:
        print("PROMOTION REJECTED:", "; ".join(result.failures))
        return 1
    print(f"PROMOTED {args.candidate} -> {args.pointer}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
