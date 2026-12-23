"""Build fs-1 features for the ingested dataset.

Usage: .venv/bin/python scripts/build_features.py [--data-dir data/processed]

Reads transactions.parquet + split_manifest.json, applies frozen
splits, builds features (hash-guarded against the manifest), writes
features.parquet + feature_build_report.json, and prints a
fraud-vs-legit median sanity table. Sanity only — feature selection
never uses the test split (design.md).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fraudguard.data.splits import SplitManifest, apply_split_manifest
from fraudguard.features.definitions import NUMERIC_FEATURES
from fraudguard.features.offline import write_features


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="data/processed")
    args = parser.parse_args()
    data_dir = Path(args.data_dir)

    df = pd.read_parquet(data_dir / "transactions.parquet")
    manifest = SplitManifest(**json.loads((data_dir / "split_manifest.json").read_text()))
    df = apply_split_manifest(df, manifest)

    features, report = write_features(df, data_dir, manifest=manifest)
    print(json.dumps(report, indent=2))

    medians = features.groupby("is_fraud")[NUMERIC_FEATURES].median().T
    medians.columns = ["legit_median", "fraud_median"]
    print("\nFraud vs legit feature medians (sanity check):")
    print(medians.to_string(float_format=lambda x: f"{x:.4f}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
