#!/usr/bin/env python3
"""Download the Sparkov dataset (CC0) and verify SHA-256 checksums.

Kaggle (kartik2112/fraud-detection) requires an account, so the
default route is the public Hugging Face mirror ``SlimG/transactions``
of the same two CSVs. Either way, files are only accepted if their
SHA-256 matches the canonical Kaggle hashes below.

WARNING: not every mirror is faithful. ``dazzle-nu/
CIS435-CreditCardFraudDetection`` is Excel-truncated with
precision-destroyed card numbers and must not be used. Checksum
verification here is mandatory, not optional.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

MIRROR_BASE = "https://huggingface.co/datasets/SlimG/transactions/resolve/main"
EXPECTED_SHA256 = {
    "fraudTrain.csv": "fd7139200dbfcbed0b6742bbe05a4f1abce532c4fef20918228a651647a3e75d",
    "fraudTest.csv": "12d553ab19440c752d2531ee1af44bb64f12cc3d3839f1649f19e81c230545f0",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(path: Path) -> bool:
    return path.exists() and sha256_file(path) == EXPECTED_SHA256[path.name]


def download_mirror(out_dir: Path) -> None:
    for name in EXPECTED_SHA256:
        dest = out_dir / name
        if verify(dest):
            print(f"{name}: already present, checksum OK")
            continue
        url = f"{MIRROR_BASE}/{name}"
        print(f"{name}: downloading from {url}")
        tmp = dest.with_suffix(".csv.part")
        urllib.request.urlretrieve(url, tmp)  # noqa: S310 (fixed https mirror URL)
        tmp.replace(dest)


def download_kaggle(out_dir: Path) -> bool:
    if shutil.which("kaggle") is None or not (Path.home() / ".kaggle" / "kaggle.json").exists():
        return False
    print("Kaggle CLI configured; downloading kartik2112/fraud-detection")
    subprocess.run(
        ["kaggle", "datasets", "download", "-d", "kartik2112/fraud-detection",
         "-p", str(out_dir), "--unzip"],
        check=True,
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="data/raw", help="output directory (default data/raw)")
    parser.add_argument("--kaggle", action="store_true", help="prefer Kaggle CLI if configured")
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not (args.kaggle and download_kaggle(out_dir)):
        download_mirror(out_dir)

    ok = True
    for name, expected in EXPECTED_SHA256.items():
        path = out_dir / name
        actual = sha256_file(path) if path.exists() else "<missing>"
        status = "OK" if actual == expected else "MISMATCH"
        ok = ok and actual == expected
        print(f"{name}: sha256 {status} ({actual})")
    if not ok:
        print("Checksum verification failed; do not use these files.", file=sys.stderr)
        return 1
    print("Dataset verified. Next: ingestion (OpenSpec Change 1).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
