"""Freeze drift reference: quantile bins from Train split + champion scores.

Usage: .venv/bin/python scripts/build_drift_reference.py \
    [--bundle artifacts/candidate-...]
Writes artifacts/drift_reference.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fraudguard.models.artifacts import load_bundle
from fraudguard.monitoring import DRIFT_FEATURES, bin_proportions


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--data-dir", default="data/processed")
    ap.add_argument("--out", default="artifacts/drift_reference.json")
    args = ap.parse_args()

    train = pd.read_parquet(
        Path(args.data_dir) / "features.parquet",
        filters=[("split", "==", "train")],
    )
    model, calibrator, metadata = load_bundle(args.bundle)
    sample = train.sample(n=min(50_000, len(train)), random_state=7)
    raw = model.predict_score(sample)
    sample = sample.assign(
        fraud_probability=np.asarray(calibrator.predict(raw), dtype=float)
    )
    manifest = json.loads(
        (Path(args.data_dir) / "split_manifest.json").read_text()
    )
    features = {}
    for name in DRIFT_FEATURES:
        values = sample[name].to_numpy(dtype=float)
        values = values[~np.isnan(values)]
        edges = sorted({float(np.quantile(values, q)) for q in np.arange(0.1, 1.0, 0.1)})
        features[name] = {
            "edges": edges,
            "expected": bin_proportions(list(values), edges),
        }
    reference = {
        "bundle_run_id": metadata.get("run_id"),
        "dataset_hash": manifest.get("dataset_hash"),
        "reference_split": "train",
        "reference_rows": int(len(sample)),
        "features": features,
    }
    Path(args.out).write_text(json.dumps(reference, indent=2))
    print(f"wrote {args.out} from {len(sample)} train rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
