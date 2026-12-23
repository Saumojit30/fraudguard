"""Chronological five-way splits: train / tune / calibrate / policy / test.

Each stage fits only on its own split (PRD §5): models on train,
hyperparameters on tune, calibrator on calibrate, decision policy on
policy, final claims on test — touched once per frozen candidate.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

SPLIT_NAMES: tuple[str, ...] = ("train", "tune", "calibrate", "policy", "test")
DEFAULT_FRACTIONS: tuple[float, ...] = (0.50, 0.15, 0.10, 0.10, 0.15)


@dataclass
class SplitManifest:
    fractions: dict[str, float]
    cut_timestamps: dict[str, str]  # max timestamp per split (test: dataset max)
    rows: dict[str, int]
    fraud: dict[str, int]
    tie_adjustments: int
    dataset_hash: str
    git_sha: str
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    def write_json(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2) + "\n")
        return path


def dataset_hash(df: pd.DataFrame) -> str:
    """Stable hash over transaction identity + timestamp + label."""
    h = hashlib.sha256()
    ordered = df.sort_values(["timestamp", "transaction_id"], kind="mergesort")
    for txn, ts, label in zip(
        ordered["transaction_id"].astype(str),
        ordered["timestamp"].astype(str),
        ordered["is_fraud"].astype(str),
        strict=True,
    ):
        h.update(f"{txn}|{ts}|{label}\n".encode())
    return h.hexdigest()


def _git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, check=True
        )
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def assign_splits(
    df: pd.DataFrame,
    fractions: tuple[float, ...] = DEFAULT_FRACTIONS,
) -> tuple[pd.DataFrame, SplitManifest]:
    """Assign each row to a chronological split; return (frame, manifest).

    Boundaries fall at cumulative row fractions. Rows sharing the exact
    boundary timestamp move entirely into the earlier split so that
    ``max(ts)`` of each split is strictly less than ``min(ts)`` of the
    next; the number of moved rows is recorded as ``tie_adjustments``.
    """
    if len(fractions) != len(SPLIT_NAMES):
        raise ValueError(f"expected {len(SPLIT_NAMES)} fractions, got {len(fractions)}")
    if any(f <= 0 for f in fractions):
        raise ValueError(f"fractions must be positive, got {fractions}")
    if abs(sum(fractions) - 1.0) > 1e-9:
        raise ValueError(f"fractions must sum to 1.0, got {sum(fractions)}")
    if len(df) < len(SPLIT_NAMES):
        raise ValueError(f"need at least {len(SPLIT_NAMES)} rows to split, got {len(df)}")

    ordered = df.sort_values(["timestamp", "transaction_id"], kind="mergesort").reset_index(
        drop=True
    )
    n = len(ordered)
    timestamps = ordered["timestamp"].to_numpy()

    boundaries: list[int] = []  # exclusive end index per split except last
    tie_adjustments = 0
    cumulative = 0.0
    for frac in fractions[:-1]:
        cumulative += frac
        end = int(round(cumulative * n))
        end = max(end, (boundaries[-1] + 1) if boundaries else 1)
        end = min(end, n - (len(SPLIT_NAMES) - len(boundaries) - 1))
        # Move tied timestamps into the earlier split.
        while end < n and timestamps[end] == timestamps[end - 1]:
            end += 1
            tie_adjustments += 1
        boundaries.append(end)

    if any(b >= n for b in boundaries) or len(set(boundaries)) != len(boundaries):
        raise ValueError("could not form non-empty chronological splits (timestamp ties?)")

    labels = pd.Series(index=ordered.index, dtype=object)
    starts = [0, *boundaries]
    ends = [*boundaries, n]
    for name, start, end in zip(SPLIT_NAMES, starts, ends, strict=True):
        labels.iloc[start:end] = name
    ordered["split"] = labels

    # Strict chronological ordering is the whole point; assert it.
    max_ts = ordered.groupby("split")["timestamp"].max()
    min_ts = ordered.groupby("split")["timestamp"].min()
    for earlier, later in zip(SPLIT_NAMES[:-1], SPLIT_NAMES[1:], strict=True):
        if not max_ts[earlier] < min_ts[later]:
            raise ValueError(f"split ordering violated: {earlier} max !< {later} min")

    manifest = SplitManifest(
        fractions=dict(zip(SPLIT_NAMES, fractions, strict=True)),
        cut_timestamps={name: str(max_ts[name]) for name in SPLIT_NAMES},
        rows={name: int((ordered["split"] == name).sum()) for name in SPLIT_NAMES},
        fraud={
            name: int(ordered.loc[ordered["split"] == name, "is_fraud"].sum())
            for name in SPLIT_NAMES
        },
        tie_adjustments=tie_adjustments,
        dataset_hash=dataset_hash(ordered),
        git_sha=_git_sha(),
    )
    return ordered, manifest


def apply_split_manifest(df: pd.DataFrame, manifest: SplitManifest) -> pd.DataFrame:
    """Assign splits using a frozen manifest's cut timestamps.

    This is how a manifest is reused: cut timestamps are frozen at
    derivation time, so appending future transactions cannot change
    earlier rows' assignments — new rows simply fall into the split
    their timestamp belongs to (the future lands in ``test``).
    Re-deriving fractions on a grown dataset would move boundaries,
    which is exactly what freezing the manifest prevents.
    """
    ordered = df.sort_values(["timestamp", "transaction_id"], kind="mergesort").reset_index(
        drop=True
    )
    labels = pd.Series("test", index=ordered.index, dtype=object)
    for name in reversed(SPLIT_NAMES[:-1]):
        cut = pd.Timestamp(manifest.cut_timestamps[name])
        labels[ordered["timestamp"] <= cut] = name
    ordered["split"] = labels
    return ordered
