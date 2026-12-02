#!/usr/bin/env python3
"""Shared text helpers for the jdcrp extraction tooling.

Kept separate so the recon script and future passes do not each redefine
normalisation and fuzzy matching. b323_audit.py deliberately keeps its own
copies: its value is being independent of the extraction code.
"""

import difflib
import json
import os
import re


def norm(text):
    """Collapse whitespace, strip. Same normalisation the layers use."""
    return re.sub(r"\s+", " ", text or "").strip()


def partial_ratio(needle, haystack):
    """Share of `needle`'s characters covered by a matching block in
    `haystack`. 1.0 means the whole snippet exists in the text."""
    if not needle:
        return 1.0
    if needle in haystack:
        return 1.0
    matcher = difflib.SequenceMatcher(None, needle, haystack, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    return matched / len(needle)


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]
