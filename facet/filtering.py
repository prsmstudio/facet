"""Content safety filter (adult / low-quality titles).

Applied to every TMDb, MDBList and Letterboxd result before image fetching. Three layers:

* Text rules on title fields and overview (word-boundary keywords, multi-word
  phrases such as ``adult film`` / ``sex worker`` / ``erotic thriller``, and
  JAV code patterns checked against titles only so overviews containing things
  like "COVID-19" are not blocked).
* TMDb keyword IDs (``BLOCKED_KEYWORD_IDS``): discover queries exclude them via
  ``without_keywords`` and non-discover sources (curated charts, person credits,
  collections) fetch each candidate's keywords and pass them to ``is_blocked``.
  Blocking porn-industry titles and explicit titles where sex is a central
  theme while leaving ordinary romance/drama alone relies on high-signal
  keywords such as ``porn star``, ``erotic thriller``, ``bdsm``, ``sex work``
  or ``unsimulated sex`` rather than broad tags like ``pornography``, ``sex``,
  ``prostitution``, ``fetish`` or ``nudity``.
* The TMDb ``adult`` flag, a manual ID blocklist and the low-engagement rule.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

# Single words matched on word boundaries in title/original/overview text.
BLOCKED_KEYWORDS = [
    "hentai", "porn", "pornographic", "pornography", "pornographer", "pornographers",
    "pornhub", "xvideos", "xnxx", "brazzers", "bangbros", "onlyfans", "nsfw",
    "erotic", "erotica", "eroticism", "erotique",
    "xxx", "av girl", "jav", "milf", "fetish", "bondage", "bdsm",
    "ecchi", "yaoi", "yuri", "uncensored", "creampie", "bukkake",
    "sexploitation", "nymphomaniac", "nymphomania", "striptease", "softcore",
    "sadomasochism", "sadomasochistic",
]

# Multi-word phrases matched after punctuation/whitespace normalization.
BLOCKED_PHRASES = [
    "adult film", "adult films", "adult filmmaking", "adult movie", "adult movies",
    "adult video", "adult videos", "adult entertainment", "adult industry",
    "adult actress", "adult actor", "adult star", "adult stars", "adult magazine",
    "adult content", "adult film actress",
    "only fans", "soft core", "hardcore porn", "hardcore pornography",
    "hardcore sex", "explicit sex", "unsimulated sex", "simulated sex",
    "sex tape", "sex tapes", "sex work", "sex worker", "sex workers",
    "sex addiction", "sex show", "sex shows", "sex club", "sex clubs",
    "sex party", "sex parties", "sex scene", "sex scenes",
    "call girl", "call girls",
    "sexual awakening", "sexual obsession", "sexual addiction",
    "sexual exploitation", "sexual fantasy", "sexual fantasies",
    "sexual pleasure", "sexual proclivity", "sexual proclivities",
    "sexually explicit", "sexual desire",
    "strip club", "strip clubs", "strip show", "strip shows", "strip tease",
    "exotic dancer", "exotic dancers", "lap dance", "lap dances",
    "erotic asphyxiation", "x rated",
]

BLOCKED_IDS = {
    1241752,
    95897,
}

# High-signal TMDb keyword IDs (names from TMDb's /search/keyword index).
# Deliberately excludes broad tags such as sex, nudity, prostitution,
# masturbation, striptease or threesome that tag many ordinary films/shows.
BLOCKED_KEYWORD_IDS: frozenset[int] = frozenset(
    {
        # Porn / adult industry
        389641,  # porn
        7344,  # porn star
        18321,  # porn industry
        15197,  # porn director
        187522,  # porn magazine
        155139,  # porn parody
        195997,  # adult filmmaking
        320667,  # adult film actress
        379142,  # adult film actor
        341305,  # japanese adult film actress
        284535,  # adult video
        342167,  # jav (japanese adult video)
        334025,  # onlyfans
        198385,  # hentai
        253977,  # adult magazine
        2727,  # porn actor
        158436,  # porn actress
        176511,  # pornographer
        199758,  # pornography addiction
        299096,  # porn addiction
        10053,  # sexploitation
        211069,  # sex show
        232651,  # sex club
        217311,  # sex party
        155477,  # softcore
        282903,  # unsimulated sex
        369770,  # x rated
        183728,  # sex tape
        184115,  # celebrity sextape
        370789,  # nsfw
        6443,  # child pornography
        345933,  # porn films
        226428,  # playboy mansion
        # Erotic / sex-central films and shows
        296713,  # erotique
        256466,  # erotic
        325693,  # erotica
        190370,  # erotic movie
        343572,  # erotic film
        207767,  # erotic thriller
        364719,  # erotic drama
        298666,  # erotic romance
        302868,  # erotic comedy
        155691,  # erotic vignettes
        337325,  # erotic anthology
        256603,  # erotic masseuse
        158713,  # bdsm
        910,  # bondage
        6373,  # sadomasochism
        7089,  # dominatrix
        9785,  # perversion
        459,  # sexual obsession
        5906,  # sex addiction
        190015,  # kinky sex
        256497,  # simulated sex
        195669,  # ecchi
        9838,  # nymphomaniac
        197505,  # nymphomania
        190178,  # sex worker
        226543,  # sex work
        3276,  # peep show
        379687,  # hardcore sex
        347060,  # explicit sex
        227944,  # strip show
        211429,  # female stripping
        171341,  # underage sex
        229706,  # sex with a minor
    }
)

# Filter out obscure content with very low engagement (vote_count < 15 and popularity < 5)
BLOCK_LOW_ENGAGEMENT = True

_KEYWORD_RE = [re.compile(rf"\b{re.escape(word)}\b", re.IGNORECASE) for word in BLOCKED_KEYWORDS]
_PHRASE_RE = [re.compile(rf"\b{re.escape(phrase)}\b", re.IGNORECASE) for phrase in BLOCKED_PHRASES]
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


def _text_is_blocked(normalized_text: str) -> bool:
    return any(pattern.search(normalized_text) for pattern in _KEYWORD_RE) or any(
        pattern.search(normalized_text) for pattern in _PHRASE_RE
    )


def keyword_blocked(keyword: Any) -> bool:
    """Return True if a TMDb keyword (dict with ``id``, int or numeric string) is blocked."""
    if isinstance(keyword, dict):
        raw_id = keyword.get("id")
    else:
        raw_id = keyword
    if isinstance(raw_id, bool):
        return False
    if isinstance(raw_id, int):
        return raw_id in BLOCKED_KEYWORD_IDS
    if isinstance(raw_id, str) and raw_id.strip().isdigit():
        return int(raw_id.strip()) in BLOCKED_KEYWORD_IDS
    return False


def is_blocked(
    item: dict[str, Any], *, keywords: Iterable[Any] | None = None
) -> bool:
    """Return True if a TMDb-style media item should not be included.

    ``keywords`` may be a list of TMDb keyword rows (``{"id": ..., "name": ...}``)
    or keyword IDs; when omitted, ``item["keywords"]`` is checked if present.
    """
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
    if _text_is_blocked(normalized_text):
        return True

    raw_titles = " ".join(t for t in title_fields if t)
    if any(pattern.search(raw_titles) for pattern in _CODE_PATTERNS):
        return True

    item_keywords = item.get("keywords") if keywords is None else keywords
    if item_keywords:
        if isinstance(item_keywords, (str, bytes, dict)):
            item_keywords = [item_keywords]
        if any(keyword_blocked(keyword) for keyword in item_keywords):
            return True

    return False
