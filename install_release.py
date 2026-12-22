"""The one way a version reaches the live folder (owner 2026-12-16).

The nightly run and the afternoon session load their code from the main checkout, each step when it starts. Changing
that folder while one of them works mixes two versions; it happened on five nights of December 2026. Work is done in
other worktrees; this command brings an approved commit into the live folder, and refuses while anything runs there.

    python install_release.py check                     what stands in the way right now (changes nothing)
    python install_release.py install <commit|branch>   check, all tests, check again, switch, log
    python install_release.py rollback                  the files of the version before the last install
    python install_release.py history

It refuses when a script of the live folder is running (only the Control Center may), when an "Ecosystem" task runs or
starts within 30 minutes, when the afternoon session holds its lock or left a log without an end (after a crash:
``--session-over "<how you know>"``), when the live folder has uncommitted changes, when the new version does not contain the live one,
when a test fails, and, inside a measurement period, when a file or setting of ``release_manifest.json``, or that list
itself, changes without ``--owner-ok "<the owner's words, date>"``. What cannot be read counts as a reason to refuse.

A switch that cannot be completed (a file held open) puts the old version back whole. After a rollback the next version
must first undo it on its branch (``git revert``), or say why not (``--keep-rollback``).

It never pushes, never starts or stops a run, and never rewrites history: a rollback is a new commit with the old files.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Iterator

from fallback_research import recorded_process_alive

ROOT = Path(__file__).resolve().parent
LOG = Path("logs") / "install_release.jsonl"
OWN_LOCK = Path("logs") / "install_release.lock"
MODULE = re.compile(r"\s-m\s+([\w.]+)")
INLINE = re.compile(r"python\S*\s(?:.*\s)?-c\s(.*)", re.DOTALL)
MANIFEST = "release_manifest.json"
LOCK_FILE = "requirements-windows-py312.lock"
QUIET_MINUTES = 30
# The Control Center serves pages and breaks no run (it needs a restart to show the new version); this command itself.
MAY_RUN = frozenset({"control_center.py", "install_release.py"})
SESSION_LOCK = Path("logs") / "afternoon_session.lock"
SESSION_END = re.compile(r"\[hibernate\] |Rest step gave up|Weekend in New York")
RUN_POINTERS = (Path("output") / "full_research_control_plane_background_latest.json",
                Path("output") / "fallback_research_latest.json")
RUN_OVER = frozenset({"completed", "completed_review_required", "completed_with_warnings", "failed", "interrupted",
                      "stopped_by_owner"})
SCRIPT = re.compile(r"[^\\/\"'\s=]+\.(?:py|ps1)\b", re.IGNORECASE)


class Refused(RuntimeError):
    """Why nothing was changed, in words for the person at the keyboard."""


@dataclass(frozen=True)
class Process:
    pid: int
    command: str


@dataclass(frozen=True)
class World:
    """What the command asks of the computer; the tests give their own answers."""
    now: Callable[[], datetime]
    processes: Callable[[], list[Process]]
    next_start: Callable[[], datetime | None]
    running_tasks: Callable[[], list[str]]
    run_tests: Callable[[Path, str], bool]


# ---------------------------------------------------------------- git


def _git(live: Path, *args: str) -> str:
    # no keyboard for git: on a file it cannot delete it would ask "try again?" and wait for ever
    done = subprocess.run(["git", *args], cwd=live, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        raise Refused(f"Το git δεν ολοκλήρωσε το «git {' '.join(args[:2])}»: {done.stderr.strip()[:300]}")
    return done.stdout.strip()


def live_folder(start: Path = ROOT) -> Path:
    """The main checkout, from whichever worktree this is called."""
    return Path(_git(start, "worktree", "list", "--porcelain").splitlines()[0].removeprefix("worktree "))


def _commit(live: Path, ref: str) -> str:
    try:
        return _git(live, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    except Refused:
        raise Refused(f"Δεν υπάρχει έκδοση με το όνομα «{ref}».") from None


def _show(live: Path, commit: str, path: str) -> dict[str, Any]:
    try:
        payload = json.loads(_git(live, "show", f"{commit}:{path}").lstrip("\ufeff"))
    except (Refused, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _manifest(live: Path, commit: str) -> dict[str, Any]:
    """``release_manifest.json`` of a version. One that cannot be read is a reason to refuse, never "no period"."""
    manifest = _show(live, commit, MANIFEST)
    period = manifest.get("period")
    if not (isinstance(period, dict) and period.get("start") and period.get("end") and isinstance(manifest.get("files"), list)):
        raise Refused(f"Το {MANIFEST} της έκδοσης {commit[:7]} δεν διαβάζεται, άρα δεν ξέρω τι φτάνει σε εντολές.")
    return manifest


# ---------------------------------------------------------------- checks


def busy_processes(live: Path, processes: list[Process]) -> list[Process]:
    """Processes that run code of the live folder. Matched by name: the launchers use relative paths, so the same script
    started from another worktree also counts. That errs on the side of waiting."""
    return [p for p in processes if live_code(live, p)]


def live_code(live: Path, process: Process) -> list[str]:
    """The scripts and modules of the live folder that a command line names (tests do not count)."""
    tracked = [n for n in _git(live, "ls-files", "*.py", "*.ps1").lower().splitlines() if not n.startswith("tests/")]
    root = ({p.name.lower() for kind in ("*.py", "*.ps1") for p in live.glob(kind)}
            | {n for n in tracked if "/" not in n}) - MAY_RUN
    inner = {n for n in tracked if "/" in n}
    modules = {n[:-3].replace("/", ".") for n in root | inner if n.endswith(".py")}
    command = process.command.lower()
    found = [name for name in SCRIPT.findall(command) if name in root]
    paths = command.replace("\\", "/")
    found += sorted(n for n in inner if re.search(rf"(?<![\w.-]){re.escape(n)}(?![\w.-])", paths))
    found += [f"-m {name}" for name in MODULE.findall(command) if name in modules]
    if code := INLINE.search(command):
        found += [f"-c {name}" for name in re.findall(r"[a-z_][\w.]*", code[1]) if name in modules]
    return list(dict.fromkeys(found))


def in_period(manifest: dict[str, Any], day: date) -> bool:
    period = manifest.get("period") or {}
    return bool(period) and str(period.get("start")) <= day.isoformat() <= str(period.get("end"))


def release_changes(live: Path, old: str, new: str) -> list[str]:
    """Files and settings of ``release_manifest.json`` (the live one or the new one) that differ between the two
    versions, and changes of that list itself: dropping a file from it would free the next version to change it."""
    manifest, after_manifest = _manifest(live, old), _manifest(live, new)
    changed = set(_git(live, "diff", "--name-only", "--no-renames", old, new).splitlines())
    out = sorted(changed & ({*manifest["files"]} | {*after_manifest["files"]}))
    out += [f"{MANIFEST}: {key}" for key in ("period", "files", "config_keys") if manifest.get(key) != after_manifest.get(key)]
    for path, keys in sorted((manifest.get("config_keys") or {}).items()):
        if path in changed:
            before, after = _show(live, old, path), _show(live, new, path)
            out += [f"{path}: {key}" for key in keys if before.get(key) != after.get(key)]
    return out


def open_session(live: Path, now: datetime) -> str | None:
    """The sign that an afternoon session may still run although no process names it: typed inside an open PowerShell
    window, the launcher shows only as "powershell.exe". Its lock is held open from its first lines to its end; before
    that version (and after a rollback) only its log can tell, which a crash leaves without an end."""
    lock = live / SESSION_LOCK
    taken = None
    if lock.is_file():
        taken = datetime.fromtimestamp(lock.stat().st_mtime)
        try:
            with lock.open("r+b"):
                pass
        except PermissionError:
            return f"η απογευματινή συνεδρία κρατά το {SESSION_LOCK.as_posix()}"
    sessions = []
    for log in (live / "logs").glob("afternoon_session_*.log"):
        try:
            sessions.append((datetime.strptime(log.stem, "afternoon_session_%Y%m%d_%H%M%S"), log))
        except ValueError:
            continue  # no session writes such a name
    if not sessions:
        return None
    started, log = max(sessions)
    if now - started > timedelta(hours=24) or SESSION_END.search(log.read_text(encoding="utf-8-sig", errors="replace")):
        return None
    if taken is not None and taken >= started:
        return None  # that session took the lock and no longer holds it: it ended or crashed
    return f"το {log.name} δεν έχει γραμμή τέλους"


def _names(live: Path, processes: list[Process]) -> list[str]:
    return [f"{', '.join(live_code(live, p))} (διεργασία {p.pid})" for p in processes]


def _held_open(live: Path, paths: list[str], mode: str) -> list[str]:
    """The files another program holds so that they cannot be opened in ``mode``."""
    held = []
    for name in paths:
        try:
            with (live / name).open(mode):
                pass
        except PermissionError:
            held.append(name)
        except OSError:
            continue
    return held


def open_run(live: Path) -> str | None:
    """A research run whose own pointer says that it works and whose process lives. Typed inside an open PowerShell
    window it shows only as "powershell.exe" between two steps. A pointer that cannot be read raises."""
    for relative in RUN_POINTERS:
        path = live / relative
        if not path.is_file():
            continue
        pointer = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(pointer, dict):
            raise ValueError(f"το {relative.as_posix()} δεν διαβάζεται")
        if str(pointer.get("status") or "") in RUN_OVER:
            continue
        if not isinstance(pointer.get("pid"), int):
            raise ValueError(f"το {relative.as_posix()} λέει ότι μια έρευνα δεν τελείωσε, αλλά όχι σε ποια διεργασία τρέχει")
        if recorded_process_alive(pointer):
            return str(pointer.get("run_id") or relative.name)
    return None


def check_quiet(live: Path, world: World, *, session_over: str = "") -> None:
    """Raises Refused unless the live folder is clean, on main, and nothing runs or is about to."""
    branch = _git(live, "rev-parse", "--abbrev-ref", "HEAD")
    if branch != "main":
        raise Refused(f"Ο ζωντανός φάκελος είναι στο branch «{branch}» και όχι στο main.")
    dirty = _git(live, "status", "--porcelain", "--untracked-files=no")
    if dirty:
        held = _held_open(live, [line[2:].strip().strip('"') for line in dirty.splitlines()], "rb")
        if held:  # git cannot read them and takes them for changed
            raise Refused(f"Άλλο πρόγραμμα κρατά ανοιχτό αρχείο του ζωντανού φακέλου: {', '.join(held)}. Κλείσ' το και ξαναδοκίμασε.")
        raise Refused("Ο ζωντανός φάκελος έχει αλλαγές χωρίς commit:\n" + dirty[:500])
    try:
        busy, starts, tasks = busy_processes(live, world.processes()), world.next_start(), world.running_tasks()
        session = None if session_over else open_session(live, world.now())
        run = open_run(live)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise Refused(f"Δεν μπόρεσα να δω τι τρέχει, άρα δεν αλλάζω τίποτα: {exc}") from exc
    if busy:
        raise Refused("Κάτι τρέχει στον ζωντανό φάκελο. Δοκίμασε όταν τελειώσει:\n"
                      + "\n".join(f"  {name}" for name in _names(live, busy)))
    if run:
        raise Refused(f"Τρέχει ακόμη η έρευνα {run}. Δοκίμασε όταν τελειώσει.")
    if tasks:
        raise Refused(f"Τρέχει προγραμματισμένη εργασία: {', '.join(tasks)}. Δοκίμασε όταν τελειώσει.")
    if session:
        raise Refused(f"Ίσως τρέχει ακόμη η απογευματινή συνεδρία: {session}. Αν ξέρεις ότι τελείωσε (π.χ. έγινε "
                      "επανεκκίνηση), πες το με --session-over \"πώς το ξέρεις\".")
    if starts is not None and starts - world.now() < timedelta(minutes=QUIET_MINUTES):
        raise Refused(f"Ξεκινά προγραμματισμένη εργασία στις {starts:%H:%M}. Χρειάζονται {QUIET_MINUTES} ελεύθερα λεπτά.")


def _check_release(live: Path, old: str, new: str, world: World, owner_ok: str) -> list[str]:
    changes = release_changes(live, old, new)
    manifest = _manifest(live, old)
    if changes and not owner_ok and in_period(manifest, world.now().date()):
        raise Refused(f"Τρέχει περίοδος μέτρησης {manifest['period'].get('id')} και αλλάζουν στοιχεία που φτάνουν σε "
                      f"εντολές: {', '.join(changes)}. Χρειάζεται το ναι του ιδιοκτήτη, με --owner-ok \"τα λόγια του, ημερομηνία\".")
    return changes


# ---------------------------------------------------------------- actions


@contextmanager
def _only_one(live: Path) -> Iterator[None]:
    """One install or rollback at a time, from the first check to the log line. Two together undid each other: the one
    whose switch failed put the old version back over the other's (debug 2026-12-16). The system releases the lock when
    the process ends, also when it crashes; the file itself says nothing."""
    path = live / OWN_LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused("Μια άλλη εγκατάσταση ή επιστροφή δουλεύει ήδη. Περίμενε να τελειώσει.") from None
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def history(live: Path) -> list[dict[str, Any]]:
    path = live / LOG
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.is_file() else []


def _changed(live: Path, old: str, new: str, kinds: str) -> list[str]:
    return _git(live, "-c", "core.quotepath=off", "diff", "--name-only", "--no-renames", f"--diff-filter={kinds}",
                old, new).splitlines()


def _put_back(live: Path, old: str, added: list[str]) -> bool:
    """The old version whole again. The folder was proven clean and ``added`` did not exist just before the switch, so
    nothing of anyone's is lost."""
    for attempt in range(3):
        if attempt:
            time.sleep(2)
        try:
            # not "reset --hard": it rewrites also a file that never changed, and fails while that one is held open
            _git(live, "reset", "--mixed", "--quiet", old)
            _git(live, "checkout", "--quiet", "--", ".")
            for name in added:
                (live / name).unlink(missing_ok=True)
            if not _git(live, "status", "--porcelain", "--untracked-files=no"):
                return True
        except (Refused, OSError):
            continue
    return False


def _switch(live: Path, entry: dict[str, Any], world: World) -> dict[str, Any]:
    old, new = entry["from"], entry["to"]
    if _git(live, "rev-parse", "HEAD") != old:
        raise Refused("Ο ζωντανός φάκελος άλλαξε στο μεταξύ. Ξεκίνα από την αρχή.")
    added, deleted = _changed(live, old, new, "A"), _changed(live, old, new, "D")
    in_the_way = [name for name in added if (live / name).exists()]
    if in_the_way:
        raise Refused(f"Η νέα έκδοση προσθέτει αρχεία που υπάρχουν ήδη στον ζωντανό φάκελο: {', '.join(in_the_way)}. "
                      "Μετακίνησέ τα πρώτα.")
    held = _held_open(live, _changed(live, old, new, "MDT"), "r+b")
    if held:
        raise Refused(f"Άλλο πρόγραμμα κρατά ανοιχτό αρχείο που αλλάζει: {', '.join(held)}. Κλείσ' το και ξαναδοκίμασε.")
    problem = ""
    try:
        _git(live, "merge", "--ff-only", "--quiet", new)
    except Refused as exc:
        problem = str(exc)
    if not problem:  # git may end well although a file it had to delete or replace stayed
        left = [name for name in deleted if (live / name).exists()]
        left += _git(live, "status", "--porcelain", "--untracked-files=no").splitlines()
        if left:
            problem = "δεν άλλαξαν όλα τα αρχεία: " + ", ".join(left)[:300]
    if problem:
        head = _git(live, "rev-parse", "HEAD")
        if head not in (old, new):
            raise Refused(f"Η αλλαγή δεν έγινε ({problem}) και κάποιος άλλος έφερε στο μεταξύ την έκδοση {head[:7]}. Δεν "
                          "γύρισα τίποτα πίσω. Δες μαζί του ποια έκδοση πρέπει να μείνει.")
        if _put_back(live, old, added):
            raise Refused(f"Η αλλαγή δεν ολοκληρώθηκε και ο φάκελος γύρισε ολόκληρος στην προηγούμενη έκδοση. Αιτία: {problem}")
        raise Refused(f"ΠΡΟΣΟΧΗ: ο ζωντανός φάκελος έμεινε με ανάμεικτα αρχεία. Αιτία: {problem}\nΚλείσε τα προγράμματα που "
                      f"χρησιμοποιούν τον φάκελο και τρέξε:\n  git -C \"{live}\" reset --hard {old}\n"
                      f"Μετά σβήσε όσα από αυτά υπάρχουν: {', '.join(added) or '-'}")
    try:
        started = _names(live, busy_processes(live, world.processes()))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        started = [f"άγνωστο: {exc}"]
    entry = {"at": world.now().astimezone().isoformat(timespec="seconds"), **entry, "started_meanwhile": started}
    path = live / LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def _check_rollback(live: Path, new: str, keep_rollback: str) -> list[str]:
    """After a rollback the branch has to undo it: git takes the old files for the newer change, so merging main into
    the branch drops silently what had been rolled back. Every logged rollback that ``new`` does not revert counts:
    refused until somebody says that its changes stay out on purpose, and from then on returned, to be said each time."""
    left_out, unanswered = [], []
    for entry in history(live):
        if entry["action"] == "rollback":
            undone = entry["to"]
            if not _git(live, "log", "--format=%H", "--fixed-strings", f"--grep=This reverts commit {undone}", f"{undone}..{new}"):
                unanswered.append(undone)
        elif entry.get("keep_rollback"):
            left_out, unanswered = left_out + unanswered, []
    if unanswered and not keep_rollback:
        commands = "\n".join(f"  git revert {undone[:7]}" for undone in reversed(unanswered))
        raise Refused("Έγινε επιστροφή στην παλιά έκδοση. Η νέα έκδοση κρατά τα παλιά αρχεία, άρα οι αλλαγές που είχαν "
                      f"αναιρεθεί θα έλειπαν. Τρέξε πρώτα στο branch:\n{commands}\n"
                      "Αν πρέπει να μείνουν έξω, πες το με --keep-rollback \"γιατί\".")
    return [undone[:7] for undone in left_out + unanswered]


def install(live: Path, ref: str, world: World, *, owner_ok: str = "", session_over: str = "",
            keep_rollback: str = "") -> dict[str, Any]:
    with _only_one(live):
        return _install(live, ref, world, owner_ok, session_over, keep_rollback)


def _install(live: Path, ref: str, world: World, owner_ok: str, session_over: str, keep_rollback: str) -> dict[str, Any]:
    check_quiet(live, world, session_over=session_over)
    old, new = _git(live, "rev-parse", "HEAD"), _commit(live, ref)
    if new == old:
        raise Refused("Αυτή η έκδοση είναι ήδη στον ζωντανό φάκελο.")
    if _git(live, "merge-base", old, new) != old:
        raise Refused("Η νέα έκδοση δεν περιέχει ό,τι είναι ήδη ζωντανό. Ενημέρωσέ την πρώτα από το main.")
    left_out = _check_rollback(live, new, keep_rollback)
    changes = _check_release(live, old, new, world, owner_ok)
    if not world.run_tests(live, new):
        raise Refused("Κάποια τεστ απέτυχαν στη νέα έκδοση. Δεν άλλαξε τίποτα.")
    check_quiet(live, world, session_over=session_over)  # the tests take minutes: a run may have started meanwhile
    return _switch(live, {"action": "install", "from": old, "to": new, "ref": ref, "release_changes": changes,
                          "owner_ok": owner_ok or None, "session_over": session_over or None,
                          "keep_rollback": keep_rollback or None, "still_left_out": left_out,
                          "lock_changed": _lock_changed(live, old, new)}, world)


def _lock_changed(live: Path, old: str, new: str) -> bool:
    return LOCK_FILE in _git(live, "diff", "--name-only", old, new).splitlines()


def rollback(live: Path, world: World, *, owner_ok: str = "", session_over: str = "") -> dict[str, Any]:
    """The files of the version before the last install, as a new commit on top. The tests are not run again: that
    version was live before."""
    with _only_one(live):
        return _rollback(live, world, owner_ok, session_over)


def _rollback(live: Path, world: World, owner_ok: str, session_over: str) -> dict[str, Any]:
    log = history(live)
    if not log or log[-1]["action"] != "install":
        raise Refused("Δεν υπάρχει εγκατάσταση για να γυρίσει πίσω.")
    last = log[-1]
    check_quiet(live, world, session_over=session_over)
    head = _git(live, "rev-parse", "HEAD")
    if head != last["to"]:
        raise Refused("Ο ζωντανός φάκελος άλλαξε μετά την τελευταία εγκατάσταση. Η επιστροφή θα έσβηνε και εκείνες τις αλλαγές.")
    changes = _check_release(live, head, last["from"], world, owner_ok)
    commit = _git(live, "commit-tree", f"{last['from']}^{{tree}}", "-p", head, "-m",
                  f"Rollback: the files of {last['from'][:7]}, the version before {head[:7]} (install_release.py)")
    return _switch(live, {"action": "rollback", "from": head, "to": commit, "restores": last["from"],
                          "release_changes": changes, "owner_ok": owner_ok or None,
                          "session_over": session_over or None, "lock_changed": _lock_changed(live, head, commit)}, world)


# ---------------------------------------------------------------- the real computer


def _powershell(script: str) -> Any:
    done = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                           "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop'; " + script],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if done.returncode != 0:
        raise OSError(done.stderr.strip()[:300] or "PowerShell failed")
    return json.loads(done.stdout) if done.stdout.strip() else []


def running_processes() -> list[Process]:
    rows = _powershell("ConvertTo-Json -Compress @(Get-CimInstance Win32_Process | "
                       "Where-Object { $_.Name -match '^(python|pythonw|py|pyw|powershell|pwsh|conhost|cmd)\\.exe$' } | "
                       "Select-Object ProcessId,Name,CommandLine)")
    hidden = [r["ProcessId"] for r in rows if not r.get("CommandLine") and not str(r["Name"]).lower().startswith("conhost")]
    if not rows or hidden:
        raise OSError(f"η λίστα διεργασιών δεν διαβάζεται ολόκληρη {hidden}")
    return [Process(int(r["ProcessId"]), str(r.get("CommandLine") or "")) for r in rows]


def next_scheduled_start() -> datetime | None:
    rows = _powershell("$t = @(Get-ScheduledTask -TaskName 'Ecosystem*' | Where-Object { $_.State -ne 'Disabled' }); "
                       "ConvertTo-Json -Compress @($t | Get-ScheduledTaskInfo | Where-Object { $_.NextRunTime } | "
                       "ForEach-Object { $_.NextRunTime.ToString('s') })")
    starts = [datetime.fromisoformat(value) for value in rows]
    return min(starts) if starts else None


def running_ecosystem_tasks() -> list[str]:
    return [str(name) for name in _powershell(
        "$t = @(Get-ScheduledTask -TaskName 'Ecosystem*'); if ($t.Count -eq 0) { throw 'no Ecosystem task' }; "
        "ConvertTo-Json -Compress @($t | Where-Object { [string]$_.State -eq 'Running' } | ForEach-Object { $_.TaskName })")]


def run_all_tests(live: Path, commit: str) -> bool:
    """The whole suite on exactly that commit, in a folder of its own that is removed afterwards."""
    with tempfile.TemporaryDirectory(prefix="install_release_", ignore_cleanup_errors=True) as folder:
        tree = Path(folder) / "version"
        _git(live, "worktree", "add", "--detach", "--quiet", str(tree), commit)
        try:
            return subprocess.run([sys.executable, "-W", "ignore", "-m", "unittest", "discover", "-s", "tests", "-p",
                                   "test_*.py"], cwd=tree).returncode == 0
        finally:
            _git(live, "worktree", "remove", "--force", str(tree))


def real_world() -> World:
    return World(now=datetime.now, processes=running_processes, next_start=next_scheduled_start,
                 running_tasks=running_ecosystem_tasks, run_tests=run_all_tests)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    looking = sub.add_parser("check")
    one = sub.add_parser("install")
    one.add_argument("ref")
    one.add_argument("--owner-ok", default="")
    one.add_argument("--keep-rollback", default="", help="after a rollback: why its changes stay out")
    back = sub.add_parser("rollback")
    back.add_argument("--owner-ok", default="")
    for action in (looking, one, back):
        action.add_argument("--session-over", default="", help="how you know that a session without an end is over")
    sub.add_parser("history")
    args = parser.parse_args(argv)
    live = live_folder()
    if args.command == "history":
        for entry in history(live):
            print(f"{entry['at']}  {entry['action']:<8} {entry['from'][:7]} -> {entry['to'][:7]}")
        return 0
    try:
        if args.command == "check":
            check_quiet(live, real_world(), session_over=args.session_over)
            print(f"[ΕΛΕΥΘΕΡΟ] Ο ζωντανός φάκελος μπορεί να αλλάξει: {live}")
            return 0
        words = {"owner_ok": args.owner_ok, "session_over": args.session_over}
        done = (install(live, args.ref, real_world(), keep_rollback=args.keep_rollback, **words) if args.command == "install"
                else rollback(live, real_world(), **words))
    except Refused as exc:
        print(f"[ΔΕΝ ΕΓΙΝΕ] {exc}")
        return 1
    print(f"[ΕΓΙΝΕ] {done['from'][:7]} -> {done['to'][:7]} στο {live}")
    if done["started_meanwhile"]:
        print("[ΠΡΟΣΟΧΗ] Κάτι ξεκίνησε την ώρα της αλλαγής και μπορεί να έχει αρχεία δύο εκδόσεων. Έλεγξέ το όταν τελειώσει:\n  "
              + "\n  ".join(done["started_meanwhile"]))
    if done.get("still_left_out"):
        print(f"[ΠΡΟΣΟΧΗ] Μένουν έξω οι αλλαγές που αναιρέθηκαν με: {', '.join(done['still_left_out'])}. "
              "Για να επιστρέψουν: git revert στο branch.")
    if done.get("lock_changed"):
        print(f"[ΠΡΟΣΟΧΗ] Άλλαξε το {LOCK_FILE}. Οι βιβλιοθήκες δεν εγκαταστάθηκαν.")
    print("Ξεκίνα ξανά το Κέντρο Ελέγχου για να δει αυτή την έκδοση.")
    if done["action"] == "install":
        print("Επιστροφή: python install_release.py rollback")
    else:
        print("Η επιστροφή είναι νέο commit που υπάρχει μόνο στον ζωντανό φάκελο. Πρέπει να σταλεί στο main, αλλιώς η "
              "επόμενη εγκατάσταση θα αρνηθεί.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
