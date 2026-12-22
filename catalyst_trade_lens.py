from __future__ import annotations

import math
from typing import Any


def _number(value: Any) -> float | None:
    """A finite number, or None when missing or unreadable: unknown stays unknown (Periklis review 2026-12-12)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def advisory_adjustments(row: dict[str, Any], *, max_adjustment: float = 0.35) -> dict[str, Any]:
    """Translate Long/Short catalyst parents into a bounded advisory signal.

    The lens cannot create a direction or bypass strategy/risk thresholds. It only
    changes each independent strategy score by a small, recorded amount.

    Unknown inputs (Periklis review 2026-12-12, docs/agent_reviews/2026-12-12/periklis.md E5): a missing long or
    short catalyst score, or a missing evidence score, gives no adjustment and is listed in ``unknown_inputs``. Before,
    a missing score read as 0 (a known short score with an unknown long one pushed the long down) and a missing
    evidence score as 0.5. An evidence score known to be 0 with a catalyst score still counts as 0.5, as before.
    """

    long_raw = _number(row.get("long_catalyst_score"))
    short_raw = _number(row.get("short_catalyst_score"))
    evidence_raw = _number(row.get("catalyst_evidence_confidence_score"))
    unknown = [name for name, value in (("long_catalyst_score", long_raw), ("short_catalyst_score", short_raw),
                                        ("catalyst_evidence_confidence_score", evidence_raw)) if value is None]
    long_score = None if long_raw is None else max(0.0, min(10.0, long_raw))
    short_score = None if short_raw is None else max(0.0, min(10.0, short_raw))
    evidence = None
    if evidence_raw is not None:
        evidence = evidence_raw / 100.0 if evidence_raw > 1.0 else evidence_raw
        evidence = max(0.0, min(1.0, evidence))
        if evidence == 0.0 and (long_score or short_score):
            evidence = 0.5
    long_adjustment = 0.0
    if not unknown:
        directional_edge = (long_score - short_score) / 10.0
        long_adjustment = max(-max_adjustment, min(max_adjustment, directional_edge * max_adjustment * evidence))
    return {
        "schema": "ecosystem.catalyst_trade_lens.v1",
        "role": "bounded_advisory_not_direction_authority",
        "long_catalyst_score": None if long_score is None else round(long_score, 3),
        "short_catalyst_score": None if short_score is None else round(short_score, 3),
        "evidence_multiplier": None if evidence is None else round(evidence, 3),
        "long_adjustment": round(long_adjustment, 3),
        "short_adjustment": round(-long_adjustment, 3),
        "unknown_inputs": unknown,
        "trade_bias": row.get("catalyst_trade_bias"),
    }
