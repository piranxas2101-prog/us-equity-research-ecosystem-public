"""When the computer needs a restart (owner 2026-12-07): once a week, on Saturday, done by the owner.

Jarvis only reminds. The ecosystem never restarts the computer: the nightly run and the session start only while the
owner is signed in to Windows, and a restart stops at the sign-in screen. Why at all: on 2026-12-07, after 25 days
without one, 0.1 GB of memory was free and the local model wrote one token every 15 seconds.

Read-only: two readings of Windows (time since boot, free memory). A reading that fails stays unknown.
"""
from __future__ import annotations

import ctypes
from datetime import datetime
import sys
from typing import Any
from zoneinfo import ZoneInfo

ATHENS = ZoneInfo("Europe/Athens")
WEEKEND_AFTER_DAYS = 3.0  # a restart later than this in the week is enough for this weekend
OVERDUE_DAYS = 8.0  # last Saturday was missed: said on any day
LOW_MEMORY_GB = 1.0
LOW_MEMORY_AFTER_DAYS = 1.0  # sooner than this another restart would not help
FRIDAY_EVENING_HOUR = 22  # the report after Friday's session is the last one before Saturday
HOW = "αφού τελειώσουν το run και ο Jarvis, και μετά συνδέσου ξανά στα Windows"


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
        (name, ctypes.c_ulonglong) for name in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                                                "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]


def uptime_days() -> float | None:
    """Days since Windows started, hibernation included; None when it cannot be read."""
    if sys.platform != "win32":
        return None
    try:
        ticks = ctypes.windll.kernel32.GetTickCount64
        ticks.restype = ctypes.c_ulonglong
        return ticks() / 86_400_000
    except (AttributeError, OSError):
        return None


def free_memory_gb() -> float | None:
    if sys.platform != "win32":
        return None
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(status)
    try:
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
    except (AttributeError, OSError):
        return None
    return status.ullAvailPhys / 1024 ** 3


def restart_reminder(now: datetime, *, uptime_days: float | None, free_gb: float | None) -> dict[str, Any]:
    """The readings and the sentence for the owner, or ``text`` None when no restart is needed now."""
    local = now.astimezone(ATHENS)
    friday_night = local.weekday() == 4 and local.hour >= FRIDAY_EVENING_HOUR
    weekend = friday_night or local.weekday() >= 5
    text = None
    if uptime_days is None:
        if weekend:
            text = f"Επανεκκίνηση του υπολογιστή: άγνωστο πότε έγινε η τελευταία· αν πέρασε εβδομάδα, κάνε μία {HOW}."
    elif free_gb is not None and free_gb < LOW_MEMORY_GB and uptime_days >= LOW_MEMORY_AFTER_DAYS:
        text = (f"Η μνήμη του υπολογιστή είναι σχεδόν γεμάτη ({free_gb:.1f} GB ελεύθερα): ".replace(".", ",")
                + f"κλείσε ό,τι δεν χρειάζεσαι ή κάνε επανεκκίνηση {HOW}.")
    elif uptime_days >= OVERDUE_DAYS or (weekend and uptime_days >= WEEKEND_AFTER_DAYS):
        when = "αύριο Σάββατο" if friday_night else "σήμερα" if weekend else "μόλις μπορέσεις"
        text = f"Κάνε επανεκκίνηση στον υπολογιστή {when} (η τελευταία έγινε πριν από {int(uptime_days)} μέρες), {HOW}."
    return {"uptime_days": None if uptime_days is None else round(uptime_days, 1),
            "free_gb": None if free_gb is None else round(free_gb, 1), "text": text}


def current(now: datetime | None = None) -> dict[str, Any]:
    return restart_reminder(now or datetime.now(ATHENS), uptime_days=uptime_days(), free_gb=free_memory_gb())
