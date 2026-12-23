"""Deterministic reason codes from feature deviations (PRD §9.5).

Signals present, not model internals. Same features in, same codes
out; at most 3, ordered by signal strength.
"""

from __future__ import annotations

import math
from collections.abc import Mapping


def reason_codes(features: Mapping[str, object], amount: float) -> list[str]:
    codes: list[str] = []

    ratio = features.get("amount_ratio_to_prior_median")
    if isinstance(ratio, (int, float)) and not math.isnan(ratio) and ratio >= 3:
        codes.append(f"AMOUNT_{int(round(ratio))}X_CARD_MEDIAN")

    geo = features.get("geo_velocity_kmh")
    if isinstance(geo, (int, float)) and not math.isnan(geo) and geo > 500:
        codes.append("GEO_VELOCITY_HIGH")

    if float(features.get("velocity_count_1h", 0)) >= 3:  # type: ignore[arg-type]
        codes.append("VELOCITY_1H_HIGH")

    if float(features.get("velocity_sum_24h", 0)) >= 1000:  # type: ignore[arg-type]
        codes.append("VELOCITY_24H_HIGH")

    if (
        int(features.get("is_night", 0)) == 1  # type: ignore[arg-type]
        and features.get("channel") == "online"
        and amount >= 200
    ):
        codes.append("NIGHT_ONLINE_HIGH_AMOUNT")

    if int(features.get("is_first_transaction", 0)) == 1:  # type: ignore[arg-type]
        codes.append("FIRST_TRANSACTION_FOR_CARD")
    elif int(features.get("merchant_novelty", 0)) == 1:  # type: ignore[arg-type]
        codes.append("NEW_MERCHANT_FOR_CARD")

    if int(features.get("category_novelty", 0)) == 1 and "FIRST_TRANSACTION_FOR_CARD" not in codes:  # type: ignore[arg-type]
        codes.append("NEW_CATEGORY_FOR_CARD")

    return codes[:3]
