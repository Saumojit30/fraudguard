"""Split-disciplined data loading for training (PRD §5).

Policy and Test rows are dropped at load time, before any candidate
code runs. "We didn't peek" is a code property: candidate functions
receive only train/tune/calibrate frames, and run records contain
no policy/test fields.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from fraudguard.data.splits import SplitManifest

TRAINING_SPLITS = ("train", "tune", "calibrate")


class TrainingDataError(RuntimeError):
    pass


def partition_features(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Split a feature frame into train/tune/calibrate, dropping the rest."""
    if "split" not in df.columns:
        raise TrainingDataError("feature frame has no split column")
    parts = {
        name: df[df["split"] == name].reset_index(drop=True) for name in TRAINING_SPLITS
    }
    for name, part in parts.items():
        if part.empty:
            raise TrainingDataError(f"split {name!r} is empty")
    return parts


def load_training_partitions(data_dir: str | Path) -> dict[str, pd.DataFrame]:
    """Load features.parquet restricted to training splits.

    Guards dataset identity via feature_build_report.json vs. the
    split manifest, and uses parquet filter pushdown so policy/test
    rows are never materialized.
    """
    data_dir = Path(data_dir)
    manifest = SplitManifest(
        **json.loads((data_dir / "split_manifest.json").read_text())
    )
    report = json.loads((data_dir / "feature_build_report.json").read_text())
    if report["dataset_hash"] != manifest.dataset_hash:
        raise TrainingDataError(
            "feature build dataset hash does not match split manifest; "
            "refusing to train against different data than the splits"
        )
    df = pd.read_parquet(
        data_dir / "features.parquet",
        filters=[("split", "in", list(TRAINING_SPLITS))],
    )
    if set(df["split"].unique()) - set(TRAINING_SPLITS):
        raise TrainingDataError("policy/test rows leaked into training load")
    return partition_features(df)
