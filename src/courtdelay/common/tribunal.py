"""Tribunal file numbers named in Federal Court registry entries.

An application for leave and judicial review of an Immigration and Refugee Board decision is
recorded with the Board's file number (e.g. ``TB9-12345``: office letter, division letter, year
digit, five digits). The number is a key to the Board's published decision; it is not a name.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

IRB_FILE_RE = re.compile(r"\b([MTV][A-C]\d)\s?-\s?(\d{5})\b")


def irb_file_numbers(texts: Iterable[str | None]) -> str | None:
    """Distinct IRB file numbers in a file's entries, in order of first mention, ';'-joined."""
    seen: dict[str, None] = {}
    for t in texts:
        for a, b in IRB_FILE_RE.findall((t or "").upper()):
            seen.setdefault(f"{a}-{b}", None)
    return ";".join(seen) or None
