"""Filesystem locations used by Facet.

Environment overrides:
    FACET_CACHE_DIR        override the TMDb JSON + image cache directory
    FACET_COLLECTIONS_DIR  override the default collections output directory
    FACET_PRESETS_DIR      override the presets directory
"""

from __future__ import annotations

import os
from pathlib import Path


def project_root() -> Path:
    """Repository root (the parent of the ``facet`` package directory)."""
    return Path(__file__).resolve().parent.parent


def cache_dir() -> Path:
    override = os.getenv("FACET_CACHE_DIR")
    return Path(override).expanduser() if override else project_root() / ".tmdb_cache"


def image_cache_dir() -> Path:
    return cache_dir() / "images"


def default_collections_dir() -> Path:
    override = os.getenv("FACET_COLLECTIONS_DIR")
    return Path(override).expanduser() if override else project_root() / "collections"


def presets_dir() -> Path:
    override = os.getenv("FACET_PRESETS_DIR")
    return Path(override).expanduser() if override else project_root() / "presets"
