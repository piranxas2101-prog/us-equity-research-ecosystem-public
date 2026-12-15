"""The one test for a trade closed late by mistake (owner 2026-12-15, RULES_REVIEW section 17).

On its own, without imports, so that Jarvis - who loads no broker code - reads the same rule as the learning.
"""
from __future__ import annotations

from typing import Any

LATE_CLOSE = "late_close"  # exit reason of a same-day trade left open by mistake and closed in a later session


def closed_late(record: dict[str, Any]) -> bool:
    """A same-day trade left open by mistake and closed in a later session: its result says nothing about its strategy
    or a same-day hold, so whoever judges trades by their real result leaves it out. Not a trade closed on a plan or
    at the end of its day whose order only filled later."""
    return record.get("exit_reason") == LATE_CLOSE
