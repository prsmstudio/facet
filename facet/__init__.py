"""Facet — media backdrop generator by PRSM Studio."""

import sys

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

from . import env as _env  # noqa: E402,F401  (loads .env on package import)

__version__ = "0.2.0"
