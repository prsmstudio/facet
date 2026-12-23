"""Content safety filter (adult / low-quality titles).

Applied to every TMDb/MDBList result before image fetching.
Keyword matching uses word boundaries (so ``jav`` does not match ``java``)
and the JAV code patterns are only checked against title fields, not overviews
(which often contain things like "COVID-19").
"""

from __future__ import annotations

import re
from typing import Any

BLOCKED_KEYWORDS = [
    "hentai", "porn", "pornography", "erotica", "xxx",
    "av girl", "jav", "milf", "fetish", "bondage",
    "bdsm", "ecchi", "yaoi", "yuri",
    "uncensored", "creampie", "bukkake",
]

BLOCKED_IDS = {
    1241752,
    95897,
}

# Filter out obscure content with very low engagement (vote_count < 15 and popularity < 5)
BLOCK_LOW_ENGAGEMENT = True

_KEYWORD_RE = [re.compile(rf"\b{re.escape(word)}\b", re.IGNORECASE) for word in BLOCKED_KEYWORDS]
_CODE_PATTERNS = [
    re.compile(r"\b[a-z]{2,5}-\d{2,5}\b", re.IGNORECASE),  # ABP-123
    re.compile(r"\bfc2\b", re.IGNORECASE),
    re.compile(r"\b\d{6,}\b"),
]


def _normalize_text(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[_\-.]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def is_blocked(item: dict[str, Any]) -> bool:
    """Return True if a TMDb-style media item should not be included."""
    if not isinstance(item, dict):
        return True

    if item.get("id") in BLOCKED_IDS:
        return True
    if item.get("adult") is True:
        return True

    if BLOCK_LOW_ENGAGEMENT and ("vote_count" in item or "popularity" in item):
        vote_count = item.get("vote_count", 0) or 0
        popularity = item.get("popularity", 0) or 0
        if vote_count < 15 and popularity < 5:
            return True

    title_fields = [
        item.get("title") or "",
        item.get("name") or "",
        item.get("original_title") or "",
        item.get("original_name") or "",
    ]
    overview = item.get("overview") or ""

    normalized_text = " ".join(_normalize_text(t) for t in [*title_fields, overview] if t)
    if any(pattern.search(normalized_text) for pattern in _KEYWORD_RE):
        return True

    raw_titles = " ".join(t for t in title_fields if t)
    if any(pattern.search(raw_titles) for pattern in _CODE_PATTERNS):
        return True

    return False
