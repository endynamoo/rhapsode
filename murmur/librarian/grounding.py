"""Grounded citations: an answer may only cite what the run actually read.

The model writes citations as `[docId:unit]`, copied from tool results. Each one
is checked against the set of passages the tools returned in this run; anything
else (an invented id, a passage from another conversation, a typo) is marked
ungrounded. The panel shows ungrounded citations greyed with a warning, and the
evals count them.
"""
from __future__ import annotations

import re

CITATION = re.compile(r"\[([0-9a-f]{12}):(\d+)\]")


def check(answer: str, retrieved: dict[str, dict]) -> dict:
    """Split citations in `answer` into grounded and ungrounded.

    `retrieved` maps "docId:unit" to the passage the tools returned for it.
    """
    grounded: list[dict] = []
    ungrounded: list[str] = []
    seen: set[str] = set()
    for match in CITATION.finditer(answer or ""):
        key = f"{match.group(1)}:{int(match.group(2))}"
        if key in seen:
            continue
        seen.add(key)
        passage = retrieved.get(key)
        if passage is None:
            ungrounded.append(key)
            continue
        grounded.append({
            "cite": key,
            "docId": match.group(1),
            "unit": int(match.group(2)),
            "title": passage.get("title", ""),
            "text": passage.get("text", ""),
        })
    return {"citations": grounded, "ungrounded": ungrounded,
            "grounded": bool(grounded) and not ungrounded}
