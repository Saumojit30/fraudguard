"""Checksum-verified candidate artifact bundle (design.md).

Bundle = model.joblib + calibrator.joblib + metadata.json +
SHA256SUMS. Load refuses on checksum mismatch or feature-schema
version mismatch. Bundles live under artifacts/ (gitignored); model
binaries never enter git.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import joblib

from fraudguard.features.definitions import FEATURE_SCHEMA_VERSION

_FILES = ("model.joblib", "calibrator.joblib", "metadata.json")


class ArtifactError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def save_bundle(
    bundle_dir: str | Path, model: Any, calibrator: Any, metadata: dict[str, object]
) -> Path:
    bundle_dir = Path(bundle_dir)
    bundle_dir.mkdir(parents=True, exist_ok=True)
    metadata = {**metadata, "feature_schema_version": FEATURE_SCHEMA_VERSION}
    joblib.dump(model, bundle_dir / "model.joblib")
    joblib.dump(calibrator, bundle_dir / "calibrator.joblib")
    (bundle_dir / "metadata.json").write_text(json.dumps(metadata, indent=2, default=str) + "\n")
    sums = "\n".join(f"{_sha256(bundle_dir / name)}  {name}" for name in _FILES)
    (bundle_dir / "SHA256SUMS").write_text(sums + "\n")
    return bundle_dir


def load_bundle(bundle_dir: str | Path) -> tuple[Any, Any, dict[str, object]]:
    bundle_dir = Path(bundle_dir)
    sums_path = bundle_dir / "SHA256SUMS"
    if not sums_path.exists():
        raise ArtifactError(f"no SHA256SUMS in {bundle_dir}")
    for line in sums_path.read_text().splitlines():
        expected, name = line.split(maxsplit=1)
        actual = _sha256(bundle_dir / name.strip())
        if actual != expected:
            raise ArtifactError(f"checksum mismatch for {name.strip()} in {bundle_dir}")
    metadata = json.loads((bundle_dir / "metadata.json").read_text())
    if metadata.get("feature_schema_version") != FEATURE_SCHEMA_VERSION:
        raise ArtifactError(
            f"feature schema {metadata.get('feature_schema_version')!r} != "
            f"current {FEATURE_SCHEMA_VERSION!r}; refusing to load"
        )
    model = joblib.load(bundle_dir / "model.joblib")
    calibrator = joblib.load(bundle_dir / "calibrator.joblib")
    return model, calibrator, metadata
