"""Jarvis writes small code changes with a local model; Claude reviews them; the owner says yes or no. A pilot in shadow.

Owner's decision 2026-12-03 (design: docs/superpowers/specs/2026-12-03-jarvis-coder-pilot-design.md). One pre-written
task from ``jarvis_coder_tasks.json`` per morning, after the debate, only when Ollama is already running (never started
here) and before ``stop_at`` Athens. The model's answer is applied in a separate git worktree and branch - never in
``main`` or the live checkout - and only to the task's own files, never to a forbidden one (Alpaca, Koulis, Thymios,
launchers, the release manifest, configuration, ``.env``, ``data``, ``output``, Jarvis's own guards). The checks run
there: compile, ruff, the task's tests, the full suite, the invariants guard. A passing branch waits for Claude's review
(``review``); only a reviewed one becomes a REVIEW proposal on the Jarvis page; only the owner's yes lets ``merge`` merge
it, done by Claude in a session with the suite and the push. Jarvis never merges, pushes or decides.

Measured (pre-registered): clean = passed every check and Claude's review without fixes. On the first ``JUDGE_AT``
reviewed attempts: at least ``MIN_CLEAN`` clean -> the pilot may take more (the owner's call); fewer -> it stops by
itself and nothing has changed.

    python jarvis_coder.py status
    python jarvis_coder.py run                                   # what jarvis.py after-nightly calls, after the debate
    python jarvis_coder.py review <attempt> --verdict pass|fixed|reject --note "..."   # Claude
    python jarvis_coder.py merge <attempt>                       # Claude, after the owner's yes
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, time as clock_time, timezone
import fnmatch
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from typing import Any, Callable
import urllib.error
import urllib.request
import uuid
from zoneinfo import ZoneInfo

import jarvis_state

ROOT = Path(__file__).resolve().parent
ATHENS = ZoneInfo("Europe/Athens")
TASKS = Path("jarvis_coder_tasks.json")
DB = Path("data") / "jarvis" / "coder.sqlite3"
PROPOSALS_DB = Path("data") / "jarvis" / "proposals.sqlite3"
WORKTREES = Path("cache") / "jarvis_coder"
OUT = Path("output") / "jarvis"
CONFIG = Path("jarvis_config.json")
SOURCE = "coder"
BRANCH_PREFIX = "jarvis-coder/"
MAX_ATTEMPTS_PER_TASK = 2
JUDGE_AT = 10
MIN_CLEAN = 3
MAX_CONTEXT_CHARS = 30000
DEFAULT_CONFIG = {"enabled": False, "models": ["qwen2.5-coder:7b", "qwen2.5:7b"], "start_before": "12:30",
                  "stop_at": "14:00", "ollama_host": "http://127.0.0.1:11434", "num_ctx": 12288, "num_predict": 3000,
                  "num_thread": 8}
# never written by the pilot, whatever a task says (the release manifest's files are added at run time)
FORBIDDEN_PATTERNS = ("alpaca_*", "koulis_*", "thymios_*", "start_*", "run_*", "resume_*", "*.ps1", "*.cmd", "*.bat",
                      ".env*", "data/*", "output/*", "cache/*", "logs/*", "models/*", ".github/*", ".claude/*",
                      "CLAUDE.md", "requirements*", "*.lock", "scanner_config.json", "period_experiments.json",
                      "release_manifest.json", "release_guard.py", "jarvis_coder*", "jarvis_tiers.py",
                      "jarvis_checks.py", "jarvis_checks.json", "jarvis_decisions.py", "jarvis_state.py",
                      "jarvis_config.json", "publish_public.py")
STATUS_GR = {"ready_for_review": "περιμένει έλεγχο από το Claude", "edit_failed": "η αλλαγή δεν εφαρμόστηκε",
             "forbidden": "άγγιξε αρχείο που απαγορεύεται", "checks_failed": "δεν πέρασε τους ελέγχους",
             "no_answer": "το μοντέλο δεν έδωσε αλλαγή", "model_failed": "η κλήση στο μοντέλο απέτυχε",
             "reviewed_pass": "πέρασε τον έλεγχο του Claude", "reviewed_fixed": "πέρασε με διορθώσεις του Claude",
             "reviewed_reject": "απορρίφθηκε από το Claude", "merged": "συγχωνεύτηκε", "declined": "όχι από σένα"}
VERDICT_GR = {"collecting": f"μαζεύει δείγμα (κρίση στις πρώτες {JUDGE_AT} ελεγμένες προσπάθειες)",
              "may_take_more": "μπορεί να πάρει περισσότερα (απόφαση δική σου)",
              "stopped": "σταμάτησε μόνος του: λίγες καθαρές προσπάθειες"}
SKIP_GR = {"disabled": "ο πιλότος είναι κλειστός", "late": "αργά για σήμερα (πριν τη συνεδρία δεν ξεκινά)",
           "ollama_not_running": "το Ollama δεν τρέχει (ο πιλότος δεν το ξεκινά)",
           "no_model": "δεν υπάρχει κανένα από τα μοντέλα κώδικα", "pilot_stopped": "ο πιλότος σταμάτησε",
           "no_task": "καμία ανοιχτή δουλειά"}
SYSTEM = ("You are a careful Python developer making one small change to an existing repository. Follow the task "
          "exactly and change only the files it lists. Keep the repository's style. Unknown values stay unknown, never "
          "a silent zero. Answer ONLY with edit blocks, no explanations.\n"
          "To create or fully rewrite a file:\nFILE: path/to/file.py\n```python\n<the whole file>\n```\n"
          "To change part of an existing file (SEARCH must copy the existing lines exactly):\npath/to/file.py\n"
          "<<<<<<< SEARCH\n<exact existing lines>\n=======\n<new lines>\n>>>>>>> REPLACE\n")


# ------------------------------------------------------------------------------------------------- parsing and guards
FILE_BLOCK = re.compile(r"^FILE:\s*`?([^\s`]+)`?\s*\n```[^\n]*\n(.*?)\n```[ \t]*$", re.S | re.M)
REPLACE_BLOCK = re.compile(r"^[`\s]*([\w./\\-]+\.\w+)[`\s]*\n(?:```[^\n]*\n)?<<<<<<< SEARCH\n(.*?)\n?=======\n(.*?)\n?"
                           r">>>>>>> REPLACE", re.S | re.M)


def parse_answer(text: str) -> list[dict[str, Any]]:
    """The model's edit blocks in the order written; anything else in the answer is ignored."""
    found = [(m.start(), {"kind": "file", "path": m.group(1), "content": m.group(2) + "\n"})
             for m in FILE_BLOCK.finditer(text or "")]
    found += [(m.start(), {"kind": "replace", "path": m.group(1).replace("\\", "/"), "search": m.group(2),
                           "replace": m.group(3)}) for m in REPLACE_BLOCK.finditer(text or "")]
    return [edit for _, edit in sorted(found, key=lambda x: x[0])]


def manifest_files(root: Path) -> set[str]:
    try:
        return {str(f) for f in json.loads((root / "release_manifest.json").read_text(encoding="utf-8-sig"))["files"]}
    except (OSError, ValueError, KeyError):
        return set()


def forbidden(path: str, manifest: set[str]) -> bool:
    """True for a path the pilot may never write: outside the repository, a release-manifest file, or a forbidden
    pattern (checked on the whole path and on its file name)."""
    posix = PurePosixPath(str(path).replace("\\", "/"))
    if posix.is_absolute() or ".." in posix.parts or ":" in str(path):
        return True
    text = str(posix)
    return text in manifest or any(fnmatch.fnmatch(text, p) or fnmatch.fnmatch(posix.name, p) for p in FORBIDDEN_PATTERNS)


def path_violations(changed: list[str], allowed: list[str], manifest: set[str]) -> list[str]:
    out = []
    for path in changed:
        if forbidden(path, manifest):
            out.append(f"{path}: απαγορεύεται")
        elif path not in allowed:
            out.append(f"{path}: όχι στη λίστα της δουλειάς")
    return out


# ------------------------------------------------------------------------------------------------------------- model
class OllamaCoder:
    """The local model through Ollama's HTTP API. It never starts Ollama."""

    def __init__(self, config: dict[str, Any]) -> None:
        self.host = str(config["ollama_host"]).rstrip("/")
        self.options = {"temperature": 0, "seed": 0, "num_ctx": int(config["num_ctx"]),
                        "num_predict": int(config["num_predict"]), "num_thread": int(config["num_thread"])}

    def _get(self, path: str) -> dict[str, Any]:
        with urllib.request.urlopen(self.host + path, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def installed(self) -> list[str] | None:
        try:
            return [str(m.get("name")) for m in self._get("/api/tags").get("models") or []]
        except (OSError, urllib.error.URLError, ValueError):
            return None

    def unload_all(self) -> None:
        """Ask the models still loaded (the debate's) to unload: memory is narrow on this computer."""
        try:
            loaded = [str(m.get("name")) for m in self._get("/api/ps").get("models") or []]
        except (OSError, urllib.error.URLError, ValueError):
            return
        for name in loaded:
            self._post({"model": name, "keep_alive": 0}, timeout=30)

    def _post(self, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        request = urllib.request.Request(self.host + "/api/generate", data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (OSError, urllib.error.URLError, ValueError):
            return {}

    def generate(self, model: str, system: str, prompt: str, timeout: float) -> str:
        body = {"model": model, "system": system, "prompt": prompt, "stream": False, "keep_alive": "2m",
                "options": self.options}
        request = urllib.request.Request(self.host + "/api/generate", data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return str(json.loads(response.read().decode("utf-8")).get("response") or "")


# ---------------------------------------------------------------------------------------------------------- git work
def _git(cwd: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])}: {(done.stderr or done.stdout).strip()[:300]}")
    return done.stdout.strip()


def _changed(worktree: Path) -> list[str]:
    lines = _git(worktree, "status", "--porcelain", "--untracked-files=all").splitlines()
    return sorted(line[3:].strip().strip('"').replace("\\", "/") for line in lines if line.strip())


def build_prompt(worktree: Path, task: dict[str, Any]) -> str:
    parts = [f"TASK ({task['id']}): {task['instruction']}",
             "Files you may create or change: " + ", ".join(task["allowed_paths"])]
    budget = MAX_CONTEXT_CHARS
    for rel in dict.fromkeys(list(task.get("context_paths") or []) + list(task["allowed_paths"])):
        path = worktree / rel
        if not path.is_file():
            parts.append(f"--- {rel} (does not exist yet)")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if len(text) > budget:
            text = text[:max(budget, 0)] + "\n... (cut)"
        budget -= len(text)
        parts.append(f"--- {rel}\n{text}")
    return "\n\n".join(parts)


def apply_edits(worktree: Path, edits: list[dict[str, Any]], allowed: list[str],
                manifest: set[str]) -> tuple[str | None, str]:
    """Apply the edits; returns (failure status or None, detail). A SEARCH not found exactly fails the attempt."""
    for edit in edits:
        path = edit["path"]
        if forbidden(path, manifest) or path not in allowed:
            return "forbidden", f"{path}: εκτός της δουλειάς ή απαγορεύεται"
        target = worktree / path
        if edit["kind"] == "file":
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(edit["content"], encoding="utf-8", newline="\n")
            continue
        if not target.is_file():
            return "edit_failed", f"{path}: δεν υπάρχει"
        text = target.read_text(encoding="utf-8")
        if edit["search"] not in text:
            return "edit_failed", f"{path}: το SEARCH δεν βρέθηκε ακριβώς"
        target.write_text(text.replace(edit["search"], edit["replace"], 1), encoding="utf-8", newline="\n")
    return None, ""


def default_checks(python: str, deadline: float) -> Callable[[Path, str, list[str], dict[str, Any]], dict[str, Any]]:
    """compile, ruff, the task's tests, the full suite, the invariants guard - in the worktree, in that order."""
    def run(worktree: Path, base: str, changed: list[str], task: dict[str, Any]) -> dict[str, Any]:
        py = [p for p in changed if p.endswith(".py")]
        steps = []
        commands = [("compile", [python, "-m", "py_compile", *py]) if py else None,
                    ("ruff", [python, "-m", "ruff", "check", *py]) if py else None,
                    ("task_tests", [python, "-m", "unittest", *task.get("test_modules", [])])
                    if task.get("test_modules") else None,
                    ("suite", [python, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"]),
                    ("invariants", [python, ".claude/skills/invariants/check_invariants.py", "--base", base])]
        for item in commands:
            if item is None:
                continue
            name, args = item
            left = deadline - time.time()
            if left < 30:
                steps.append({"name": name, "ok": False, "detail": "χωρίς χρόνο"})
                break
            try:
                done = subprocess.run(args, cwd=worktree, capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", timeout=left)
                tail = (done.stdout + done.stderr).strip().splitlines()[-3:]
                ok = done.returncode == 0
                steps.append({"name": name, "ok": ok, "detail": " | ".join(tail)[:400]})
            except subprocess.TimeoutExpired:
                steps.append({"name": name, "ok": False, "detail": "ξεπέρασε τον χρόνο"})
                ok = False
            if not ok:
                break
        return {"passed": bool(steps) and all(s["ok"] for s in steps), "steps": steps}
    return run


def attempt(root: Path, task: dict[str, Any], client: Any, model: str, *,
            checks: Callable[[Path, str, list[str], dict[str, Any]], dict[str, Any]],
            timeout: float = 1800) -> dict[str, Any]:
    """One attempt in its own worktree and branch. The live checkout and ``main`` are never written."""
    attempt_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]
    branch = f"{BRANCH_PREFIX}{task['id']}-{attempt_id}"
    worktree = root / WORKTREES / f"wt-{attempt_id}"
    base = _git(root, "rev-parse", "HEAD")
    manifest = manifest_files(root)
    out: dict[str, Any] = {"attempt_id": attempt_id, "task_id": task["id"], "model": model, "branch": None,
                           "base": base, "head": None, "files": [], "checks": None, "detail": "",
                           "worktree": str(worktree), "started_at": datetime.now(timezone.utc).isoformat()}
    started = time.time()
    worktree.parent.mkdir(parents=True, exist_ok=True)
    _git(root, "worktree", "add", "-q", "-b", branch, str(worktree), base)
    keep = False
    try:
        bad = [p for p in task["allowed_paths"] if forbidden(p, manifest)]
        try:
            answer = "" if bad else client.generate(model, SYSTEM, build_prompt(worktree, task), timeout)
        except (OSError, urllib.error.URLError, ValueError) as exc:
            out.update(status="model_failed", detail=type(exc).__name__)
            return out
        edits = parse_answer(answer)
        if bad:
            out.update(status="forbidden", detail="η δουλειά ζητά αρχείο που απαγορεύεται: " + ", ".join(bad))
            return out
        if not edits:
            out.update(status="no_answer", detail=answer[:300])
            return out
        failure, detail = apply_edits(worktree, edits, task["allowed_paths"], manifest)
        out["files"] = _changed(worktree)
        if failure:
            out.update(status=failure, detail=detail)
            return out
        violations = path_violations(out["files"], task["allowed_paths"], manifest)
        if violations:
            out.update(status="forbidden", detail="; ".join(violations))
            return out
        if not out["files"]:
            out.update(status="no_answer", detail="καμία αλλαγή")
            return out
        out["checks"] = checks(worktree, base, out["files"], task)
        if not out["checks"]["passed"]:
            out.update(status="checks_failed")
            return out
        _git(worktree, "add", "-A")
        _git(worktree, "-c", "user.name=Jarvis (local model)", "-c", "user.email=jarvis@localhost.invalid",
             "commit", "-q", "-m", f"Jarvis coder pilot: {task['id']} ({model}) - waiting for Claude's review")
        out.update(status="ready_for_review", branch=branch, head=_git(worktree, "rev-parse", "HEAD"))
        keep = True
        return out
    finally:
        out["seconds"] = round(time.time() - started, 1)
        _git(root, "worktree", "remove", "--force", str(worktree), check=False)
        shutil.rmtree(worktree, ignore_errors=True)
        _git(root, "worktree", "prune", check=False)
        if not keep:
            _git(root, "branch", "-D", branch, check=False)


# --------------------------------------------------------------------------------------------------------- the store
def _connect(root: Path) -> sqlite3.Connection:
    path = root / DB
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS attempts (attempt_id TEXT PRIMARY KEY, task_id TEXT NOT NULL,"
                 " model TEXT, status TEXT NOT NULL, branch TEXT, base TEXT, head TEXT, files_json TEXT,"
                 " checks_json TEXT, detail TEXT, seconds REAL, started_at TEXT, review TEXT, review_note TEXT,"
                 " reviewed_at TEXT)")
    conn.commit()
    return conn


def record(root: Path, out: dict[str, Any]) -> None:
    with closing(_connect(root)) as conn:
        conn.execute("INSERT OR REPLACE INTO attempts (attempt_id, task_id, model, status, branch, base, head,"
                     " files_json, checks_json, detail, seconds, started_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (out["attempt_id"], out["task_id"], out.get("model"), out["status"], out.get("branch"),
                      out.get("base"), out.get("head"), json.dumps(out.get("files") or []),
                      json.dumps(out.get("checks")), out.get("detail"), out.get("seconds"), out.get("started_at")))
        conn.commit()


def _attempts(root: Path) -> list[dict[str, Any]]:
    if not (root / DB).exists():
        return []
    with closing(_connect(root)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute("SELECT * FROM attempts ORDER BY attempt_id")]


def _get(root: Path, attempt_id: str) -> dict[str, Any]:
    found = [a for a in _attempts(root) if a["attempt_id"] == attempt_id]
    if not found:
        raise ValueError(f"unknown attempt: {attempt_id}")
    return found[0]


def _set_status(root: Path, attempt_id: str, status: str, **fields: Any) -> None:
    with closing(_connect(root)) as conn:
        sets = ", ".join(f"{k}=?" for k in ("status", *fields))
        conn.execute(f"UPDATE attempts SET {sets} WHERE attempt_id=?", (status, *fields.values(), attempt_id))
        conn.commit()


def review(root: Path, attempt_id: str, verdict: str, note: str, *, delete_branch: bool = True) -> dict[str, Any]:
    """Claude's review of a ready attempt: ``pass`` (clean), ``fixed`` (Claude changed it on the branch) or ``reject``
    (the branch is deleted)."""
    if verdict not in ("pass", "fixed", "reject"):
        raise ValueError("verdict must be pass, fixed or reject")
    item = _get(root, attempt_id)
    if item["status"] != "ready_for_review":
        raise ValueError(f"attempt {attempt_id} is {item['status']}, not waiting for review")
    head = item["head"]
    if verdict == "fixed" and item.get("branch"):
        head = _git(root, "rev-parse", item["branch"])
    _set_status(root, attempt_id, f"reviewed_{verdict}", review=verdict, review_note=note, head=head,
                reviewed_at=datetime.now(timezone.utc).isoformat())
    if verdict == "reject" and delete_branch and item.get("branch"):
        _git(root, "branch", "-D", item["branch"], check=False)
    return _get(root, attempt_id)


def _owner_decision(root: Path, attempt_id: str) -> str | None:
    path = root / PROPOSALS_DB
    if not path.exists():
        return None
    with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as conn:
        row = conn.execute("SELECT decision FROM decisions WHERE proposal_id=? ORDER BY at DESC LIMIT 1",
                           (jarvis_state.proposal_id(SOURCE, attempt_id),)).fetchone()
    return row[0] if row else None


def merge(root: Path, attempt_id: str) -> dict[str, Any]:
    """Claude, after the owner's yes: merge the reviewed branch into the checkout's current branch (no push)."""
    item = _get(root, attempt_id)
    if item["status"] not in ("reviewed_pass", "reviewed_fixed"):
        raise ValueError(f"attempt {attempt_id} is {item['status']}: Claude's review must pass first")
    decision = _owner_decision(root, attempt_id)
    if decision != "yes":
        if decision == "no":
            _set_status(root, attempt_id, "declined")
            _git(root, "branch", "-D", item["branch"], check=False)
        raise ValueError(f"attempt {attempt_id}: the owner's answer is {decision or 'not given yet'}, not yes")
    _git(root, "merge", "--no-ff", "-q", item["branch"], "-m",
         f"Merge Jarvis coder pilot {attempt_id} ({item['task_id']}): reviewed by Claude, owner said yes")
    _git(root, "branch", "-d", item["branch"], check=False)
    _set_status(root, attempt_id, "merged")
    return _get(root, attempt_id)


def proposals(root: Path) -> list[jarvis_state.Proposal]:
    """The reviewed attempts waiting for the owner's yes/no (REVIEW: ``coder`` is never AUTO)."""
    out = []
    for a in _attempts(root):
        if a["status"] not in ("reviewed_pass", "reviewed_fixed"):
            continue
        files = json.loads(a["files_json"] or "[]")
        out.append(jarvis_state.Proposal(
            source=SOURCE, source_key=a["attempt_id"],
            title=f"Κώδικας από τον Jarvis ({a['task_id']}, {a['model']}): {STATUS_GR[a['status']]}",
            evidence={"verdict": a["status"], "run_id": a["attempt_id"], "branch": a["branch"], "files": files,
                      "review_note": a["review_note"], "criterion_id": a["head"]},
            change=("Αν πεις ναι: το Claude τη συγχωνεύει στο main με tests (python jarvis_coder.py merge "
                    f"{a['attempt_id']}); αν πεις όχι, το branch σβήνεται. Ο Jarvis δεν συγχωνεύει ποτέ."),
            rules_review="Jarvis coder pilot (2026-12-03)"))
    return out


def summary(root: Path) -> dict[str, Any]:
    items = _attempts(root)
    finished = [a for a in items if a["status"] not in ("ready_for_review",)]
    reviewed_or_failed = [a for a in finished if a["status"] != "model_failed"]
    judged = reviewed_or_failed[:JUDGE_AT]
    clean = sum(a["review"] == "pass" for a in judged)  # Claude found nothing to fix
    if len(judged) < JUDGE_AT:
        verdict = "collecting"
    else:
        verdict = "may_take_more" if clean >= MIN_CLEAN else "stopped"
    by_model: dict[str, dict[str, int]] = {}
    for a in items:
        cell = by_model.setdefault(str(a["model"]), {"attempts": 0, "checks_passed": 0, "clean": 0})
        cell["attempts"] += 1
        cell["checks_passed"] += a["status"] not in ("edit_failed", "forbidden", "checks_failed", "no_answer",
                                                     "model_failed")
        cell["clean"] += a["review"] == "pass"
    latest = items[-1] if items else None
    return {"attempts": len(items),
            "checks_passed": sum(c["checks_passed"] for c in by_model.values()),
            "reviewed": sum(a["review"] is not None for a in items), "clean": clean, "judged": len(judged),
            "verdict": verdict, "by_model": by_model,
            "waiting_review": [a["attempt_id"] for a in items if a["status"] == "ready_for_review"],
            "latest": None if latest is None else {k: latest[k] for k in ("attempt_id", "task_id", "status", "model",
                                                                          "detail", "seconds")}}


# ------------------------------------------------------------------------------------------------------- the morning
def load_config(root: Path) -> dict[str, Any]:
    try:
        block = json.loads((root / CONFIG).read_text(encoding="utf-8-sig")).get("coder") or {}
    except (OSError, ValueError):
        block = {}
    return {**DEFAULT_CONFIG, **block}


def load_tasks(root: Path) -> list[dict[str, Any]]:
    try:
        return list(json.loads((root / TASKS).read_text(encoding="utf-8-sig")).get("tasks") or [])
    except (OSError, ValueError):
        return []


def pick_task(tasks: list[dict[str, Any]], attempts: list[dict[str, Any]]) -> dict[str, Any] | None:
    for task in tasks:
        tried = [a for a in attempts if a["task_id"] == task.get("id")]
        done = any(a["status"] in ("ready_for_review", "reviewed_pass", "reviewed_fixed", "merged") for a in tried)
        if task.get("state") == "open" and not done and len(tried) < MAX_ATTEMPTS_PER_TASK:
            return task
    return None


def _hhmm(text: str) -> clock_time:
    hours, minutes = str(text).split(":")
    return clock_time(int(hours), int(minutes))


def run_morning(root: Path, *, client: Any = None, config: dict[str, Any] | None = None, now: datetime | None = None,
                attempt_fn: Callable[..., dict[str, Any]] = attempt, python: str = sys.executable) -> dict[str, Any]:
    """One attempt, if everything allows it; otherwise the reason it was skipped. Never starts Ollama."""
    config = config or load_config(root)
    now = (now or datetime.now(ATHENS)).astimezone(ATHENS)
    if not config.get("enabled"):
        return {"skipped": "disabled"}
    if now.time() >= _hhmm(config["start_before"]):
        return {"skipped": "late"}
    if summary(root)["verdict"] == "stopped":
        return {"skipped": "pilot_stopped"}
    task = pick_task(load_tasks(root), _attempts(root))
    if task is None:
        return {"skipped": "no_task"}
    client = client or OllamaCoder(config)
    installed = client.installed()
    if installed is None:
        return {"skipped": "ollama_not_running"}
    model = next((m for m in config["models"] if m in installed), None)
    if model is None:
        return {"skipped": "no_model"}
    client.unload_all()
    stop = datetime.combine(now.date(), _hhmm(config["stop_at"]), tzinfo=ATHENS)
    deadline = time.time() + max((stop - now).total_seconds(), 0)
    out = attempt_fn(root, task, client, model, checks=default_checks(python, deadline),
                     timeout=max(deadline - time.time(), 60))
    record(root, out)
    write_report(root)
    return out


def render(result: dict[str, Any]) -> str:
    lines = ["# Κώδικας από τον Jarvis (πιλότος σε shadow)", "",
             "Ο Jarvis γράφει μικρές αλλαγές με τοπικό μοντέλο σε δικό του branch· τις ελέγχει το Claude· λες εσύ "
             "ναι ή όχι. Τίποτα δεν μπαίνει στο main χωρίς τα τρία βήματα.", "",
             f"Προσπάθειες {result['attempts']} · πέρασαν τους ελέγχους {result['checks_passed']} · ελέγχθηκαν από το "
             f"Claude {result['reviewed']} · καθαρές {result['clean']} από {result['judged']} που μετρούν · "
             f"συμπέρασμα: **{VERDICT_GR[result['verdict']]}** (κρίση στις {JUDGE_AT}, χρειάζονται {MIN_CLEAN} "
             "καθαρές).", ""]
    if result["waiting_review"]:
        lines.append("Περιμένουν έλεγχο από το Claude: " + ", ".join(result["waiting_review"]))
    for model, cell in result["by_model"].items():
        lines.append(f"- {model}: {cell['attempts']} προσπάθειες, {cell['checks_passed']} πέρασαν τους ελέγχους, "
                     f"{cell['clean']} καθαρές")
    return "\n".join(lines) + "\n"


def write_report(root: Path) -> dict[str, Any]:
    result = summary(root)
    folder = root / OUT
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "coder_latest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "coder_latest.md").write_text(render(result), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("run")
    rev = sub.add_parser("review")
    rev.add_argument("attempt_id")
    rev.add_argument("--verdict", required=True, choices=("pass", "fixed", "reject"))
    rev.add_argument("--note", default="")
    mer = sub.add_parser("merge")
    mer.add_argument("attempt_id")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if args.command == "run":
        result = run_morning(root)
    elif args.command == "review":
        result = review(root, args.attempt_id, args.verdict, args.note)
    elif args.command == "merge":
        result = merge(root, args.attempt_id)
    else:
        result = write_report(root)
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
