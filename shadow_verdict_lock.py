"""The first final verdict of a pre-registered shadow test, kept for good (owner 2026-12-04).

A shadow measurement is judged once. Its verdict is recomputed from the data every night, so without a lock an event
that becomes known later with an earlier date (a closed position appended late, a price gap filled) could change a
verdict already reported to the owner. Here the first final verdict (a pass, no clear gain, or the deadline without
the sample) is written to ``data/shadow_verdict_locks.json`` with its judged sample and returned from then on; what
today's data would say is kept beside it, for information only.

One exception, by design: a ``deadline_insufficient`` lock holds only while the measurement's deadline is the one it
was locked under, so an extension the owner decides (a new deadline in the code, with Claude) reopens it. Anything
else - re-judging a pass or a no - is the owner's call: remove the entry by hand, with a reason in the commit message.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

STORE = Path("data") / "shadow_verdict_locks.json"
DEADLINE_VERDICT = "deadline_insufficient"


def load(root: Path) -> dict[str, Any]:
    try:
        data = json.loads((root / STORE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(root: Path, store: dict[str, Any]) -> None:
    path = root / STORE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def apply(root: Path, key: str, verdict: str, judged: dict[str, Any] | None, *, final: set[str] | tuple[str, ...],
          deadline: str, write: bool = True, now: datetime | None = None) -> dict[str, Any]:
    """The verdict to report for ``key``: the locked one if there is one, else today's - locked now if it is final.
    Returns ``verdict``, ``judged``, ``lock`` (when and under which deadline, or None) and ``today`` (what today's
    data say, kept for information)."""
    store = load(root)
    held = store.get(key)
    if held and (held.get("verdict") != DEADLINE_VERDICT or held.get("deadline") == deadline):
        return {"verdict": held["verdict"], "judged": held.get("judged"), "today": verdict,
                "lock": {"locked_at": held.get("locked_at"), "deadline": held.get("deadline")}}
    if verdict not in final:
        return {"verdict": verdict, "judged": judged, "today": verdict, "lock": None}
    entry = {"verdict": verdict, "judged": judged, "deadline": deadline,
             "locked_at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")}
    if write:
        _save(root, {**store, key: entry})
    return {"verdict": verdict, "judged": judged, "today": verdict,
            "lock": {"locked_at": entry["locked_at"], "deadline": deadline} if write else None}
