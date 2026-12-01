"""The release fingerprint: what reaches orders, as one id (owner 2026-11-18, ADR-002, RULES_REVIEW section 14).

``release_manifest.json`` lists the files (and the scanner_config sections) that decide which trade opens, how big
and when it closes. ``fingerprint`` hashes their content into a ``release_id``; a missing file is recorded as
missing, never skipped. Every Jarvis pass appends a snapshot to ``data/release_log.jsonl``; ``for_session`` tells which
release a session ran under, from the snapshots taken before and after it, and says so plainly when it changed on the
day (the id is then unknown, not guessed). ``period_changes`` lists every change inside the measurement period.

Libraries (2026-12-01, after the OpenBB 5 upgrade): every snapshot also records the installed versions of the
distributions in ``DISTRIBUTIONS`` (one not installed is recorded as "unknown", never an empty string), and
``period_changes`` lists every version change inside the period apart (``library_changes``). They are NOT folded into
``release_id`` (owner 2026-12-01: "no to release_id, it stays a separate list").

It reads files only. It never stops, blocks or changes a session, an order or a commit: it makes a change visible.

    python release_guard.py          # print the current release_id and the files behind it
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
from importlib import metadata
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
MANIFEST = "release_manifest.json"
LOG = Path("data") / "release_log.jsonl"
NEW_YORK = ZoneInfo("America/New_York")
SESSION_OPEN_HOUR = 9  # New York; snapshots before 09:00 count as "before the session"
# Third-party distributions that feed the order path: imported by the files in release_manifest.json (pandas, numpy,
# yfinance, exchange-calendars, TA-Lib) or feeding the data they read (openbb-core: Giannis / short-gate data after
# the OpenBB 5 upgrade). Kept here, not in release_manifest.json, because that file is frozen during P1 (2026-12-01);
# owner 2026-12-01: it stays here until P1 ends (2026-12-18); after that it can move into the manifest as a
# "distributions" list.
DISTRIBUTIONS = ("pandas", "numpy", "yfinance", "exchange-calendars", "TA-Lib", "openbb-core")
UNKNOWN = "unknown"
# Code review 2026-12-01 (owner "yes"): the named list misses indirect dependencies (tzdata behind exchange-calendars,
# curl_cffi / requests behind yfinance, ...). One more entry covers them: a hash of every installed distribution's
# name==version. It says *that* something changed; the named entries say which. Also outside release_id.
ALL_PACKAGES = "all-installed-packages"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_manifest(root: Path = ROOT) -> dict[str, Any]:
    return json.loads((root / MANIFEST).read_text(encoding="utf-8-sig"))


def fingerprint(root: Path = ROOT, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    """{"release_id", "files": {path: sha | "missing"}, "config_keys": {file: {key: sha | "missing"}}}. Line endings
    are normalised so a checkout's CRLF does not look like a change."""
    manifest = manifest or load_manifest(root)
    files: dict[str, str] = {}
    for rel in sorted(manifest.get("files") or []):
        path = root / rel
        files[rel] = _sha(path.read_bytes().replace(b"\r\n", b"\n")) if path.is_file() else "missing"
    keys: dict[str, dict[str, str]] = {}
    for rel, wanted in sorted((manifest.get("config_keys") or {}).items()):
        try:
            config = json.loads((root / rel).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            config = None
        keys[rel] = {k: ("missing" if not isinstance(config, dict) or k not in config else
                         _sha(json.dumps(config[k], sort_keys=True, ensure_ascii=False).encode("utf-8")))
                     for k in sorted(wanted)}
    release_id = _sha(json.dumps({"files": files, "config_keys": keys}, sort_keys=True).encode("utf-8"))[:16]
    return {"release_id": release_id, "files": files, "config_keys": keys}


def library_versions(names: tuple[str, ...] | list[str] = DISTRIBUTIONS) -> dict[str, str]:
    """{distribution: installed version | "unknown"} - a distribution not installed is an explicit unknown."""
    out: dict[str, str] = {}
    for name in names:
        try:
            out[name] = metadata.version(name) or UNKNOWN
        except metadata.PackageNotFoundError:
            out[name] = UNKNOWN
    return out


def environment_fingerprint() -> str:
    """sha256[:16] of the sorted name==version of every installed distribution; "unknown" when none can be read."""
    pairs = set()
    for dist in metadata.distributions():
        name, version = (dist.metadata["Name"] or "").strip().lower(), (dist.version or "").strip()
        if name:
            pairs.add(f"{name}=={version or UNKNOWN}")
    return _sha("\n".join(sorted(pairs)).encode("utf-8"))[:16] if pairs else UNKNOWN


def recorded_libraries() -> dict[str, str]:
    """What a snapshot records: the named distributions plus the whole-environment fingerprint."""
    return {**library_versions(), ALL_PACKAGES: environment_fingerprint()}


def snapshot(root: Path, kind: str, *, now: datetime | None = None,
             libraries: dict[str, str] | None = None) -> dict[str, Any]:
    """Append the current fingerprint and library versions to the log (one line per Jarvis pass) and return it."""
    now = now or datetime.now(timezone.utc)
    entry = {"at": now.astimezone(timezone.utc).isoformat(timespec="seconds"), "kind": kind, **fingerprint(root),
             "libraries": recorded_libraries() if libraries is None else dict(libraries)}
    path = root / LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    return entry


def read_log(root: Path) -> list[dict[str, Any]]:
    path = root / LOG
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return sorted(out, key=lambda e: str(e.get("at")))


def _ny(entry: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(entry["at"])).astimezone(NEW_YORK)


def for_session(log: list[dict[str, Any]], session: date) -> dict[str, Any]:
    """The release a session ran under: the last snapshot before that day's 09:00 New York and the first one after it
    (Jarvis passes in the morning and after the session). Same id on both sides: that id. Different: ``changed_on_day``
    with both ids and release_id None. No snapshot before: unknown (None), never guessed from a later one."""
    cut = datetime.combine(session, datetime.min.time(), NEW_YORK).replace(hour=SESSION_OPEN_HOUR)
    before = [e for e in log if _ny(e) <= cut]
    after = [e for e in log if cut < _ny(e) <= cut.replace(hour=23, minute=59)]
    if not before:
        return {"release_id": None, "basis": "unknown"}
    first = before[-1]["release_id"]
    if after and after[0]["release_id"] != first:
        return {"release_id": None, "basis": "changed_on_day", "before": first, "after": after[0]["release_id"]}
    return {"release_id": first, "basis": "snapshot"}


def changed_files(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    out = [f for f in sorted(set(old.get("files") or {}) | set(new.get("files") or {}))
           if (old.get("files") or {}).get(f) != (new.get("files") or {}).get(f)]
    for rel in sorted(set(old.get("config_keys") or {}) | set(new.get("config_keys") or {})):
        a, b = (old.get("config_keys") or {}).get(rel) or {}, (new.get("config_keys") or {}).get(rel) or {}
        out += [f"{rel}:{k}" for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
    return out


def changed_libraries(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, str]]:
    """[{package, from, to}] between two snapshots. A snapshot taken before versions were recorded (no "libraries")
    or a package one side did not record says nothing: no change is claimed from a missing record."""
    a, b = old.get("libraries"), new.get("libraries")
    if not isinstance(a, dict) or not isinstance(b, dict):
        return []
    return [{"package": p, "from": str(a[p]), "to": str(b[p])} for p in sorted(set(a) & set(b)) if a[p] != b[p]]


def period_changes(log: list[dict[str, Any]], manifest: dict[str, Any]) -> dict[str, Any]:
    """Every release change from the period's start to its end (New York dates), with the files behind it, and every
    library version change apart (``library_changes``; release_id does not include them)."""
    period = manifest.get("period") or {}
    start, end = str(period.get("start") or ""), str(period.get("end") or "")
    inside = [e for e in log if start <= _ny(e).date().isoformat() <= end]
    earlier = [e for e in log if _ny(e).date().isoformat() < start]
    previous = earlier[-1] if earlier else None
    changes, library_changes = [], []
    for entry in inside:
        if previous is not None and entry["release_id"] != previous["release_id"]:
            changes.append({"at": entry["at"], "from": previous["release_id"], "to": entry["release_id"],
                            "files": changed_files(previous, entry)})
        packages = changed_libraries(previous, entry) if previous is not None else []
        if packages:
            library_changes.append({"at": entry["at"], "packages": packages})
        previous = entry
    return {"period": period.get("id"), "start": start, "end": end,
            "start_release": (earlier[-1]["release_id"] if earlier else (inside[0]["release_id"] if inside else None)),
            "changes": changes, "library_changes": library_changes}


def main() -> int:
    current = fingerprint(ROOT)
    print(json.dumps({"release_id": current["release_id"],
                      "missing": [f for f, h in current["files"].items() if h == "missing"],
                      "libraries": recorded_libraries()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
