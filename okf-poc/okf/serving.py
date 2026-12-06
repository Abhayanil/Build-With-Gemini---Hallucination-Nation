"""Serving rule: which entries may an answer be built from, as of a date.

This is the single source of truth. The search API, the indexer and the eval
runner must all use `eligible` (or reproduce it exactly).
"""
from __future__ import annotations

from datetime import date

from .schema import Entry, Status


def eligible(entry: Entry, as_of: date) -> bool:
    if entry.status != Status.approved:
        return False
    if entry.effective_from > as_of:
        return False
    return entry.effective_to is None or as_of <= entry.effective_to
