"""Title scoring modes used to decide which titles land in the focal bubble."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any


def score_title(item: dict[str, Any], mode: str = "recency_bonus") -> float:
    """Score a TMDb item by popularity and release recency.

    ``recency_bonus`` (T1): smooth day-level bonus, strongly boosts new releases.
    ``sqrt_age`` (T2): year-level decay, gentler on back catalog titles.
    """
    pop = float(item.get("popularity", 0) or 0)
    date_str = item.get("release_date") or item.get("first_air_date") or ""
    if not date_str:
        return pop

    try:
        release = datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        return pop

    if mode == "sqrt_age":
        age = max(1, datetime.now().year - release.year)
        return pop / math.sqrt(age)

    if mode == "recency_bonus":
        age_days = max(1, (datetime.now() - release).days)
        return pop * (1.0 + 1200.0 / (age_days + 100))

    raise ValueError(f"Unknown score_mode {mode!r}")
