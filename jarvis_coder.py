"""Jarvis writes small code changes with a local model; Claude reviews them; the owner says yes or no. A pilot in shadow.

Owner's decision 2026-12-03 (design: docs/superpowers/specs/2026-12-03-jarvis-coder-pilot-design.md). One pre-written
task from ``jarvis_coder_tasks.json`` per morning, after the debate, only when Ollama is already running (never started
here) and before ``stop_at`` Athens. The model's answer is applied in a separate git worktree and branch - never in
``main`` or the live checkout - and only to the task's own files, never to a forbidden one (Alpaca, Koulis, Thymios,
launchers, the release manifest, configuration, ``.env``, ``data``, ``output``, Jarvis's own guards), and never with a
new risky import or call (network, processes, file deletion, ``eval``, ``.env``). The checks run there, with the
credentials left out of the environment: compile, ruff, the task's tests, the full suite, the invariants guard. A
passing branch waits for Claude's review (``review``); only a reviewed one becomes a REVIEW proposal on the Jarvis
page; only the owner's yes lets ``merge`` merge it - the very commit Claude reviewed - done by Claude in a session
with the suite and the push. Jarvis never merges, pushes or decides.

Measured (pre-registered): clean = passed every check and Claude's review without fixes. Judged once on the first
``JUDGE_AT`` attempts that count (a model that did not answer in time, or a task too large for the model's window, is
a skip, not a judgment): at least ``MIN_CLEAN`` clean -> the pilot may take more (the owner's call); fewer -> it stops
by itself and nothing has changed. Every attempt records the model's speed (tokens/s read and written), so a slow
morning says where the time went.

    python jarvis_coder.py status
    python jarvis_coder.py run                                   # what jarvis.py after-nightly calls, after the debate
    python jarvis_coder.py --root <main checkout> review <attempt> --verdict pass|fixed|reject --note "..."   # Claude
    python jarvis_coder.py --root <main checkout> merge <attempt>   # Claude, after the owner's yes

``--root`` must be the main checkout: the attempts are stored in its ``data/jarvis``.
"""
from __future__ import annotations

import argparse
import ast
from contextlib import closing
from datetime import datetime, time as clock_time, timezone
import fnmatch
import hashlib
import http.client
import json
import os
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
# owner 2026-12-05: the "Ecosystem code review" conversation reviews Jarvis's code (it may fix it: verdict "fixed"),
# then the owner gives the final yes/no; Jarvis cannot wake a conversation, so it tells the owner whom to ask
REVIEWER = "Ecosystem code review"


def review_request(attempt_ids: list[str]) -> str:
    """What the owner says, and to whom, for the attempts waiting for Claude's review."""
    asks = ", ".join(f"«κάνε review τον κώδικα του Jarvis {a}»" for a in attempt_ids)
    return f"περιμένει review: πες στη συνομιλία {REVIEWER} {asks}"
PROPOSALS_DB = Path("data") / "jarvis" / "proposals.sqlite3"
WORKTREES = Path("cache") / "jarvis_coder"
OUT = Path("output") / "jarvis"
CONFIG = Path("jarvis_config.json")
SOURCE = "coder"
BRANCH_PREFIX = "jarvis-coder/"
MAX_ATTEMPTS_PER_TASK = 2
JUDGE_AT = 10
MIN_CLEAN = 3
ANSWER_KEPT = 12000  # characters of the model's answer kept with the attempt
CHARS_PER_TOKEN = 3.0  # code and English, rounded down so the estimate errs on the large side
# 2026-12-03 review: the first real attempt (num_ctx 12288, num_predict 3000, a whole 15k-character file) ran out of
# its 30 minutes on the owner's CPU; the window is smaller now and tasks show excerpts (``file.py#name``).
DEFAULT_CONFIG = {"enabled": False, "models": ["qwen2.5-coder:7b", "qwen2.5:7b"], "start_before": "12:30",
                  "stop_at": "14:00", "checks_minutes": 25, "ollama_host": "http://127.0.0.1:11434", "num_ctx": 8192,
                  "num_predict": 1500, "num_thread": 8}
# never written by the pilot, whatever a task says (the release manifest's files are added at run time)
FORBIDDEN_PATTERNS = ("alpaca_*", "koulis_*", "thymios_*", "start_*", "run_*", "resume_*", "*.ps1", "*.cmd", "*.bat",
                      ".env*", "data/*", "output/*", "cache/*", "logs/*", "models/*", ".github/*", ".claude/*", ".git*",
                      "CLAUDE.md", "requirements*", "*.lock", "scanner_config.json", "period_experiments.json",
                      "release_manifest.json", "release_guard.py", "jarvis_coder*", "jarvis_tiers.py",
                      "jarvis_checks.py", "jarvis_checks.json", "jarvis_decisions.py", "jarvis_state.py",
                      "jarvis_config.json", "publish_public.py",
                      # code review 2026-12-13 (M5): what moves lessons, gates, the debate or the owner's page
                      "agent_learning_control_plane.py", "trader_advice.py", "paper_learning.py", "jarvis_learning.py",
                      "debate_shadow.py", "jarvis_chat.py", "control_center.py",
                      # the tests that guard those files, and what changes how Python, ruff or the tests start
                      "test_alpaca_*", "test_koulis_*", "test_thymios_*", "test_release_*", "test_jarvis_coder*",
                      "test_jarvis_tiers*", "test_jarvis_decisions*", "test_powershell_*", "test_invariants*",
                      "pyproject.toml", "ruff.toml", ".ruff.toml", "setup.cfg", "setup.py", "tox.ini", "conftest.py",
                      "sitecustomize.py", "usercustomize.py", "*.pth", "__init__.py")
# what a pilot change may not bring in that its file did not already have (review 2026-12-03): network, processes,
# deleting files, running strings as code, the protected modules - the model's code runs in the checks
RISKY_IMPORTS = {"subprocess", "socket", "requests", "urllib", "urllib3", "http", "httpx", "aiohttp", "ftplib",
                 "smtplib", "telnetlib", "webbrowser", "ctypes", "multiprocessing", "winreg", "_winapi", "pickle",
                 "marshal", "shutil", "importlib", "alpaca", "alpaca_trade_api", "openai", "anthropic", "ollama"}
RISKY_MODULE_PATTERNS = ("alpaca_*", "koulis_*", "thymios_*", "start_*", "run_*", "resume_*", "jarvis_coder*",
                         "publish_public", "release_guard")
RISKY_CALLS = {"eval", "exec", "compile", "__import__", "breakpoint"}
RISKY_ATTRIBUTES = {"system", "popen", "unlink", "rmdir", "removedirs", "rmtree", "startfile", "kill",
                    "execv", "execve", "spawnl", "spawnv", "import_module"}
# the checks run the model's code: only what Python, git and the tests need, never the credentials
ENV_KEEP = ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "COMSPEC", "TEMP", "TMP", "USERPROFILE", "HOME",
            "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA", "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE", "OS", "LANG", "TZ")
SKIP_STATUSES = ("model_failed", "context_too_large", "task_error")  # not the model's code: not judged
STATUS_GR = {"ready_for_review": "περιμένει έλεγχο από το Claude", "edit_failed": "η αλλαγή δεν εφαρμόστηκε",
             "forbidden": "άγγιξε αρχείο ή εντολή που απαγορεύεται", "checks_failed": "δεν πέρασε τους ελέγχους",
             "no_answer": "το μοντέλο δεν έδωσε αλλαγή", "model_failed": "η κλήση στο μοντέλο απέτυχε ή άργησε",
             "context_too_large": "η δουλειά δεν χωρά στο παράθυρο του μοντέλου",
             "task_error": "η δουλειά δείχνει κάτι που δεν υπάρχει",
             "reviewed_pass": "πέρασε τον έλεγχο του Claude", "reviewed_fixed": "πέρασε με διορθώσεις του Claude",
             "reviewed_reject": "απορρίφθηκε από το Claude", "merged": "συγχωνεύτηκε", "declined": "όχι από σένα"}
VERDICT_GR = {"collecting": f"μαζεύει δείγμα (κρίση στις πρώτες {JUDGE_AT} προσπάθειες που μετρούν)",
              "may_take_more": "μπορεί να πάρει περισσότερα (απόφαση δική σου)",
              "stopped": "σταμάτησε μόνος του: λίγες καθαρές προσπάθειες"}
SKIP_GR = {"disabled": "ο πιλότος είναι κλειστός", "late": "αργά για σήμερα (πριν τη συνεδρία δεν ξεκινά)",
           "ollama_not_running": "το Ollama δεν τρέχει (ο πιλότος δεν το ξεκινά)",
           "no_model": "δεν υπάρχει κανένα από τα μοντέλα κώδικα", "pilot_stopped": "ο πιλότος σταμάτησε",
           "no_task": "καμία ανοιχτή δουλειά"}
SYSTEM = ("You are a careful Python developer making one small change to an existing repository. Follow the task "
          "exactly and change only the files it lists. Keep the repository's style. Unknown values stay unknown, never "
          "a silent zero. Answer ONLY with edit blocks in the format shown before the task, no explanations.\n")


# ------------------------------------------------------------------------------------------------- parsing and guards
# a path line (``FILE: x.py``, ``x.py``, ``# x.py``, ``**x.py**``) followed by a fenced block: the whole file
FILE_BLOCK = re.compile(r"^(?:FILE:\s*|#+\s*|\*\*)?`?([\w./\\-]+\.\w+)`?(?:\*\*)?:?[ \t]*\n```[^\n]*\n(.*?)\n```[ \t]*$",
                        re.S | re.M)
REPLACE_BLOCK = re.compile(r"^[`\s]*([\w./\\-]+\.\w+)[`\s]*\n(?:```[^\n]*\n)?<<<<<<< SEARCH\n(.*?)\n?=======\n(.*?)\n?"
                           r">>>>>>> REPLACE", re.S | re.M)


def parse_answer(text: str) -> list[dict[str, Any]]:
    """The model's edit blocks in the order written; anything else in the answer is ignored."""
    found = [(m.start(), {"kind": "file", "path": m.group(1).replace("\\", "/"), "content": m.group(2) + "\n"})
             for m in FILE_BLOCK.finditer(text or "") if "<<<<<<< SEARCH" not in m.group(2)]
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


def _risky(source: str) -> set[str] | None:
    """The risky imports, calls and strings in a Python source; None when it does not parse (the compile check
    reports that)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    out: set[str] = set()

    def module(name: str) -> None:
        top = name.split(".")[0]
        if top in RISKY_IMPORTS or any(fnmatch.fnmatch(top, p) for p in RISKY_MODULE_PATTERNS):
            out.add(f"import {top}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                module(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            module(node.module)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in RISKY_CALLS:
            out.add(f"{node.func.id}()")
        elif isinstance(node, ast.Attribute) and node.attr in RISKY_ATTRIBUTES:
            out.add(f".{node.attr}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and ".env" in node.value:
            out.add("'.env'")
    return out


def risky_additions(worktree: Path, base: str, changed: list[str]) -> list[str]:
    """What the change brings into a Python file that its version at ``base`` did not have."""
    out = []
    for path in changed:
        target = worktree / path
        if not path.endswith(".py") or not target.is_file():
            continue
        new = _risky(target.read_text(encoding="utf-8", errors="replace"))
        if new is None:
            continue
        old_text = subprocess.run(["git", "show", f"{base}:{path}"], cwd=worktree, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace")
        old = _risky(old_text.stdout) if old_text.returncode == 0 else set()
        added = sorted(new - (old or set()))
        if added:
            out.append(f"{path}: νέο {', '.join(added)}")
    return out


# ------------------------------------------------------------------------------------------------------------- model
def _speed(chunk: dict[str, Any]) -> dict[str, Any]:
    """Ollama's own timings of the call (durations in ns) as counts, seconds and tokens per second."""
    def rate(count: Any, duration: Any) -> float | None:
        return round(count / (duration / 1e9), 1) if count and duration else None

    return {"prompt_tokens": chunk.get("prompt_eval_count"), "written_tokens": chunk.get("eval_count"),
            "prompt_tps": rate(chunk.get("prompt_eval_count"), chunk.get("prompt_eval_duration")),
            "written_tps": rate(chunk.get("eval_count"), chunk.get("eval_duration")),
            "load_seconds": round(chunk["load_duration"] / 1e9, 1) if chunk.get("load_duration") else None,
            "done_reason": chunk.get("done_reason")}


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
        except (OSError, urllib.error.URLError, ValueError, http.client.HTTPException):
            return None

    def unload_all(self) -> None:
        """Ask the models still loaded (the debate's) to unload: memory is narrow on this computer."""
        try:
            loaded = [str(m.get("name")) for m in self._get("/api/ps").get("models") or []]
        except (OSError, urllib.error.URLError, ValueError, http.client.HTTPException):
            return
        for name in loaded:
            self._post({"model": name, "keep_alive": 0}, timeout=30)

    def _post(self, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        request = urllib.request.Request(self.host + "/api/generate", data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except (OSError, urllib.error.URLError, ValueError, http.client.HTTPException):
            return {}

    def generate(self, model: str, system: str, prompt: str, deadline: float) -> tuple[str, dict[str, Any]]:
        """The answer, streamed, and how the call went. Stops at ``deadline`` (epoch seconds) with what it has and
        ``error`` set; never raises for a slow or absent server."""
        body = {"model": model, "system": system, "prompt": prompt, "stream": True, "keep_alive": "2m",
                "options": self.options}
        request = urllib.request.Request(self.host + "/api/generate", data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
        started, parts, stats = time.time(), [], {}
        try:
            # the socket timeout covers each wait for the next piece (the prompt is read before the first one)
            with urllib.request.urlopen(request, timeout=max(deadline - time.time(), 1)) as response:
                for raw in response:
                    if not raw.strip():
                        continue
                    chunk = json.loads(raw)
                    if chunk.get("error"):
                        stats["error"] = str(chunk["error"])[:200]
                        break
                    parts.append(str(chunk.get("response") or ""))
                    if chunk.get("done"):
                        stats.update(_speed(chunk))
                        break
                    if time.time() > deadline:
                        stats["error"] = "deadline"
                        break
        except (OSError, urllib.error.URLError, ValueError, http.client.HTTPException) as exc:
            stats["error"] = type(exc).__name__
        stats.update(seconds=round(time.time() - started, 1), pieces=len(parts))
        if "written_tokens" not in stats and parts:  # stopped early: speed from the pieces written so far
            stats["written_tokens"] = len(parts)
        return "".join(parts), stats


# ---------------------------------------------------------------------------------------------------------- git work
def _git(cwd: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and done.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])}: {(done.stderr or done.stdout).strip()[:300]}")
    return done.stdout.strip()


def _changed(worktree: Path) -> list[str]:
    """Changed and new files, NUL-separated and never stripped (code review 2026-12-13, M1: a stripped " M x.py" lost
    its leading space and line[3:] its first letter). A rename's second entry (its old path) is skipped."""
    done = subprocess.run(["git", "status", "--porcelain", "-z", "--untracked-files=all"], cwd=worktree,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode != 0:
        raise RuntimeError(f"git status: {(done.stderr or done.stdout).strip()[:300]}")
    entries = done.stdout.split("\0")
    paths: list[str] = []
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:].replace("\\", "/"))
        if entry[0] in "RC":
            index += 1
    return sorted(paths)


def _digest(worktree: Path, paths: list[str]) -> dict[str, str | None]:
    return {p: hashlib.sha256((worktree / p).read_bytes()).hexdigest() if (worktree / p).is_file() else None
            for p in paths}


SPEC = re.compile(r"^(?P<path>[^#:]+?)(?:#(?P<name>[\w.]+)|:(?P<first>\d+)-(?P<last>\d+))?$")


def _named_lines(text: str, name: str) -> tuple[int, int] | None:
    """First and last line of a top-level function, class, constant or ``Class.method`` (with its decorators)."""
    body = ast.parse(text).body
    *outer, last = name.split(".")
    for part in outer:
        body = next((n.body for n in body if isinstance(n, ast.ClassDef) and n.name == part), [])
    for node in body:
        names = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = [node.target.id]
        if last in names:
            first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
            return first, int(node.end_lineno or node.lineno)
    return None


def excerpted_paths(task: dict[str, Any]) -> set[str]:
    """The files the task shows only in part."""
    matches = [SPEC.match(spec) for spec in task.get("context_paths") or []]
    return {m.group("path") for m in matches if m and (m.group("name") or m.group("first"))}


def context_blocks(worktree: Path, task: dict[str, Any]) -> list[str]:
    """The files the model sees. ``context_paths`` entries are ``file``, ``file#name`` (a function, class, constant or
    ``Class.method``) or ``file:first-last``; an allowed file is shown whole unless an excerpt of it is listed.
    Raises ``ValueError`` for an excerpt that does not exist (the task is wrong, not the model)."""
    specs = list(task.get("context_paths") or [])
    excerpted = excerpted_paths(task)
    specs += [p for p in task["allowed_paths"] if p not in excerpted and p not in specs]
    out = []
    for spec in dict.fromkeys(specs):
        match = SPEC.match(spec)
        if not match:
            raise ValueError(f"bad context entry: {spec}")
        rel, name = match.group("path"), match.group("name")
        path = worktree / rel
        if not path.is_file():
            if name or match.group("first") or rel not in task["allowed_paths"]:
                raise ValueError(f"{rel} does not exist")
            out.append(f"--- {rel} (does not exist yet)")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        if name:
            span = _named_lines(text, name)
            if span is None:
                raise ValueError(f"{rel} has no {name}")
        elif match.group("first"):
            span = (int(match.group("first")), min(int(match.group("last")), len(lines)))
        else:
            out.append(f"--- {rel} (whole file)\n{text}")
            continue
        out.append(f"--- {rel} (excerpt, lines {span[0]}-{span[1]} of {len(lines)})\n"
                   + "\n".join(lines[span[0] - 1:span[1]]))
    return out


def answer_format(worktree: Path, task: dict[str, Any]) -> str:
    """The edit format of each file the task may write, with its real path: the model copies the example, so a
    placeholder path came back as the path (2026-12-05 and 2026-12-07)."""
    out = ["ANSWER FORMAT. Copy each path exactly as written here."]
    for path in task["allowed_paths"]:
        if (worktree / path).is_file():
            out.append(f"To change {path}, one block per change; never write the whole file. SEARCH copies the existing "
                       f"lines exactly, enough of them to be unique, and only the lines around the change:\n{path}\n"
                       "<<<<<<< SEARCH\n<exact existing lines>\n=======\n<new lines>\n>>>>>>> REPLACE")
        else:
            out.append(f"To create {path}:\nFILE: {path}\n```python\n<the whole file>\n```")
    return "\n".join(out)


FAILURE_EN = {"forbidden": "it wrote a path or used a call that is not allowed",
              "edit_failed": "its edit could not be applied", "checks_failed": "the checks failed",
              "no_answer": "it had no usable edit block", "reviewed_reject": "the reviewer rejected it"}


def previous_failure(attempts: list[dict[str, Any]], task_id: str) -> str | None:
    """Why the task's last judged attempt failed, for the next one: at temperature 0 the same prompt gives the same
    answer. None for a first attempt, or when the model never got to answer."""
    judged = [a for a in attempts if a["task_id"] == task_id and a["status"] in FAILURE_EN]
    if not judged:
        return None
    last = judged[-1]
    try:
        steps = (json.loads(last.get("checks_json") or "null") or {}).get("steps") or []
    except ValueError:
        steps = []
    why = [str(last.get("review_note") or ""), str(last.get("detail") or "")]
    why += [f"{s.get('name')}: {s.get('detail') or ''}" for s in steps if not s.get("ok")]
    detail = " | ".join(w for w in why if w)[:600]
    return f"Your previous answer to this task was rejected: {FAILURE_EN[last['status']]}" + (f" ({detail})" if detail
                                                                                            else "") + "."


def build_prompt(worktree: Path, task: dict[str, Any]) -> str:
    """The files first, the task last (a small model follows what it read last)."""
    previous = task.get("previous_failure")
    return "\n\n".join([*context_blocks(worktree, task),
                        "Files you may create or change: " + ", ".join(task["allowed_paths"]),
                        answer_format(worktree, task), *([previous] if previous else []),
                        f"TASK ({task['id']}): {task['instruction']}"])


def prompt_tokens(system: str, prompt: str) -> int:
    return int((len(system) + len(prompt)) / CHARS_PER_TOKEN) + 1


def apply_edits(worktree: Path, edits: list[dict[str, Any]], allowed: list[str],
                manifest: set[str], excerpted: set[str] | None = None) -> tuple[str | None, str]:
    """Apply the edits; returns (failure status or None, detail). A SEARCH that is not found exactly once fails the
    attempt; an empty SEARCH only creates a file that does not exist yet. A file the model saw only in excerpts is
    never rewritten whole: the rest of it would be lost."""
    for edit in edits:
        path = edit["path"]
        if forbidden(path, manifest) or path not in allowed:
            return "forbidden", f"{path}: εκτός της δουλειάς ή απαγορεύεται"
        target = worktree / path
        if edit["kind"] == "file" and path in (excerpted or set()) and target.exists():
            return "edit_failed", f"{path}: ολόκληρο αρχείο ενώ είδε μόνο αποσπάσματα (use SEARCH/REPLACE blocks)"
        if edit["kind"] == "file" or (not edit["search"].strip() and not target.exists()):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(edit["content"] if edit["kind"] == "file" else edit["replace"] + "\n",
                              encoding="utf-8", newline="\n")
            continue
        if not target.is_file():
            return "edit_failed", f"{path}: δεν υπάρχει"
        text = target.read_text(encoding="utf-8")
        found = text.count(edit["search"]) if edit["search"].strip() else 0
        if found != 1:
            return "edit_failed", f"{path}: το SEARCH βρέθηκε {found} φορές (πρέπει ακριβώς μία)"
        target.write_text(text.replace(edit["search"], edit["replace"], 1), encoding="utf-8", newline="\n")
    return None, ""


def check_env() -> dict[str, str]:
    """The environment the checks run in: no credentials, no user site packages, no bytecode left behind."""
    env = {k: v for k, v in os.environ.items() if k.upper() in ENV_KEEP}
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    return env


WHY = re.compile(r"^(FAIL|ERROR):|^\w*(Error|Exception)\b|.*AssertionError|^[A-Z]+\d{3,4} ")


def _check_detail(text: str, ok: bool) -> str:
    """What a check said: its last lines, and for a failure the failing tests and their assertion lines too."""
    lines = [line.rstrip() for line in text.strip().splitlines()]
    if ok:
        return " | ".join(lines[-3:])[:400]
    why = [line for line in lines if WHY.match(line)]
    return " | ".join(list(dict.fromkeys(why))[:12] + lines[-2:])[:1500]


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
        env = check_env()
        for item in commands:
            if item is None:
                continue
            name, args = item
            left = deadline - time.time()
            if left < 30:
                steps.append({"name": name, "ok": False, "detail": "χωρίς χρόνο"})
                break
            started = time.time()
            try:
                done = subprocess.run(args, cwd=worktree, capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", timeout=left, env=env)
                ok = done.returncode == 0
                steps.append({"name": name, "ok": ok, "detail": _check_detail(done.stdout + done.stderr, ok),
                              "seconds": round(time.time() - started, 1)})
            except subprocess.TimeoutExpired:
                steps.append({"name": name, "ok": False, "detail": "ξεπέρασε τον χρόνο"})
                ok = False
            if not ok:
                break
        return {"passed": bool(steps) and all(s["ok"] for s in steps), "steps": steps}
    return run


def attempt(root: Path, task: dict[str, Any], client: Any, model: str, *,
            checks: Callable[[Path, str, list[str], dict[str, Any]], dict[str, Any]],
            model_deadline: float | None = None, context_tokens: int = DEFAULT_CONFIG["num_ctx"],
            answer_tokens: int = DEFAULT_CONFIG["num_predict"]) -> dict[str, Any]:
    """One attempt in its own worktree and branch. The live checkout and ``main`` are never written."""
    attempt_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]
    branch = f"{BRANCH_PREFIX}{task['id']}-{attempt_id}"
    worktree = root / WORKTREES / f"wt-{attempt_id}"
    base = _git(root, "rev-parse", "HEAD")
    manifest = manifest_files(root)
    out: dict[str, Any] = {"attempt_id": attempt_id, "task_id": task["id"], "model": model, "branch": None,
                           "base": base, "head": None, "files": [], "checks": None, "detail": "", "model_stats": None,
                           "worktree": str(worktree), "started_at": datetime.now(timezone.utc).isoformat()}
    started = time.time()
    worktree.parent.mkdir(parents=True, exist_ok=True)
    _git(root, "worktree", "add", "-q", "-b", branch, str(worktree), base)
    keep = False
    try:
        bad = [p for p in task["allowed_paths"] if forbidden(p, manifest)]
        if bad:
            out.update(status="forbidden", detail="η δουλειά ζητά αρχείο που απαγορεύεται: " + ", ".join(bad))
            return out
        try:
            prompt = build_prompt(worktree, task)
        except (ValueError, SyntaxError, OSError) as exc:
            out.update(status="task_error", detail=str(exc)[:300])
            return out
        need = prompt_tokens(SYSTEM, prompt) + answer_tokens
        if need > context_tokens:  # Ollama would silently drop the start of the prompt
            out.update(status="context_too_large", detail=f"~{need} tokens για παράθυρο {context_tokens}")
            return out
        answer, stats = client.generate(model, SYSTEM, prompt, model_deadline or time.time() + 1800)
        out.update(model_stats=stats, answer=answer[:ANSWER_KEPT])  # kept for Claude's reading of the measurement
        if stats.get("error"):
            out.update(status="model_failed", detail=f"{stats['error']} μετά από {stats.get('seconds')} s, "
                                                     f"{stats.get('written_tokens', stats.get('pieces'))} tokens γραμμένα")
            return out
        edits = parse_answer(answer)
        if not edits:
            cut = " (κόπηκε στο όριο tokens)" if stats.get("done_reason") == "length" else ""
            out.update(status="no_answer", detail=(answer[:300] + cut))
            return out
        failure, detail = apply_edits(worktree, edits, task["allowed_paths"], manifest, excerpted_paths(task))
        out["files"] = _changed(worktree)
        if failure:
            out.update(status=failure, detail=detail)
            return out
        violations = path_violations(out["files"], task["allowed_paths"], manifest)
        violations += risky_additions(worktree, base, out["files"])
        if violations:
            out.update(status="forbidden", detail="; ".join(violations))
            return out
        if not out["files"]:
            out.update(status="no_answer", detail="καμία αλλαγή")
            return out
        before = _digest(worktree, out["files"])
        out["checks"] = checks(worktree, base, out["files"], task)
        if not out["checks"]["passed"]:
            out.update(status="checks_failed")
            return out
        # the checks ran the model's code: what is committed must be exactly what was vetted
        tracked_after = [p for p in _git(worktree, "diff", "--name-only", "HEAD").splitlines() if p]
        moved = sorted(set(tracked_after) - set(out["files"]))
        if _digest(worktree, out["files"]) != before or moved:
            out.update(status="forbidden", detail="οι έλεγχοι άλλαξαν αρχεία: " + ", ".join(moved or out["files"]))
            return out
        _git(worktree, "add", "--", *out["files"])
        _git(worktree, "-c", "user.name=Jarvis (local model)", "-c", "user.email=jarvis@localhost.invalid",
             "commit", "-q", "-m",f"Jarvis coder pilot: {task['id']} ({model}) - waiting for Claude's review")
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
COLUMNS = {"model_stats_json": "TEXT", "answer": "TEXT"}


def _connect(root: Path) -> sqlite3.Connection:
    path = root / DB
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS attempts (attempt_id TEXT PRIMARY KEY, task_id TEXT NOT NULL,"
                 " model TEXT, status TEXT NOT NULL, branch TEXT, base TEXT, head TEXT, files_json TEXT,"
                 " checks_json TEXT, detail TEXT, seconds REAL, started_at TEXT, review TEXT, review_note TEXT,"
                 " reviewed_at TEXT, model_stats_json TEXT, answer TEXT)")
    have = {row[1] for row in conn.execute("PRAGMA table_info(attempts)")}
    for name, kind in COLUMNS.items():  # a store made before 2026-12-03's review
        if name not in have:
            conn.execute(f"ALTER TABLE attempts ADD COLUMN {name} {kind}")
    conn.commit()
    return conn


def record(root: Path, out: dict[str, Any]) -> None:
    with closing(_connect(root)) as conn:
        conn.execute("INSERT OR REPLACE INTO attempts (attempt_id, task_id, model, status, branch, base, head,"
                     " files_json, checks_json, detail, seconds, started_at, model_stats_json, answer)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (out["attempt_id"], out["task_id"], out.get("model"), out["status"], out.get("branch"),
                      out.get("base"), out.get("head"), json.dumps(out.get("files") or []),
                      json.dumps(out.get("checks")), out.get("detail"), out.get("seconds"), out.get("started_at"),
                      json.dumps(out.get("model_stats")), out.get("answer")))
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


def _branch_head(root: Path, branch: str | None) -> str | None:
    if not branch:
        return None
    return _git(root, "rev-parse", "--verify", "-q", f"refs/heads/{branch}", check=False) or None


def review(root: Path, attempt_id: str, verdict: str, note: str, *, delete_branch: bool = True) -> dict[str, Any]:
    """Claude's review of a ready attempt: ``pass`` (clean: the branch is still the model's commit), ``fixed`` (Claude
    changed it on the branch; the new head is what the owner is asked about) or ``reject`` (the branch is deleted)."""
    if verdict not in ("pass", "fixed", "reject"):
        raise ValueError("verdict must be pass, fixed or reject")
    item = _get(root, attempt_id)
    if item["status"] != "ready_for_review":
        raise ValueError(f"attempt {attempt_id} is {item['status']}, not waiting for review")
    head = item["head"]
    if verdict != "reject" and item.get("branch"):
        now = _branch_head(root, item["branch"])
        if now is None:
            raise ValueError(f"attempt {attempt_id}: branch {item['branch']} is gone")
        if verdict == "pass" and now != item["head"]:
            raise ValueError(f"attempt {attempt_id}: the branch moved since the model's commit - that is 'fixed'")
        head = now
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
    """Claude, after the owner's yes: merge the reviewed commit into the checkout's current branch (no push). Refuses
    when the branch moved after the review - the owner said yes to that commit, not to a later one."""
    item = _get(root, attempt_id)
    if item["status"] not in ("reviewed_pass", "reviewed_fixed"):
        raise ValueError(f"attempt {attempt_id} is {item['status']}: Claude's review must pass first")
    decision = _owner_decision(root, attempt_id)
    if decision != "yes":
        if decision == "no":
            _set_status(root, attempt_id, "declined")
            _git(root, "branch", "-D", item["branch"], check=False)
        raise ValueError(f"attempt {attempt_id}: the owner's answer is {decision or 'not given yet'}, not yes")
    if _branch_head(root, item["branch"]) != item["head"]:
        raise ValueError(f"attempt {attempt_id}: {item['branch']} is not the reviewed commit {item['head']}")
    _git(root, "merge", "--no-ff", "-q", item["head"], "-m",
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
    counted = [a for a in items if a["status"] not in SKIP_STATUSES]
    judged = counted[:JUDGE_AT]  # the first ten that count, in the order they were tried
    clean = sum(a["review"] == "pass" for a in judged)  # Claude found nothing to fix
    final = len(judged) == JUDGE_AT and all(a["status"] != "ready_for_review" for a in judged)
    verdict = ("may_take_more" if clean >= MIN_CLEAN else "stopped") if final else "collecting"
    by_model: dict[str, dict[str, int]] = {}
    for a in items:
        cell = by_model.setdefault(str(a["model"]), {"attempts": 0, "skipped": 0, "checks_passed": 0, "clean": 0})
        cell["attempts"] += 1
        cell["skipped"] += a["status"] in SKIP_STATUSES
        cell["checks_passed"] += a["status"] not in ("edit_failed", "forbidden", "checks_failed", "no_answer",
                                                     *SKIP_STATUSES)
        cell["clean"] += a["review"] == "pass"
    latest = items[-1] if items else None
    speed = None
    if latest is not None:
        stats = json.loads(latest.get("model_stats_json") or "null") or {}
        speed = {k: stats.get(k) for k in ("prompt_tokens", "prompt_tps", "written_tokens", "written_tps", "seconds")}
    return {"attempts": len(items), "skipped": sum(c["skipped"] for c in by_model.values()),
            "checks_passed": sum(c["checks_passed"] for c in by_model.values()),
            "reviewed": sum(a["review"] is not None for a in items), "clean": clean, "judged": len(judged),
            "verdict": verdict, "by_model": by_model,
            "waiting_review": [a["attempt_id"] for a in items if a["status"] == "ready_for_review"],
            "latest": None if latest is None else {**{k: latest[k] for k in ("attempt_id", "task_id", "status",
                                                                             "model", "detail", "seconds")},
                                                   "speed": speed}}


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
    config = {**DEFAULT_CONFIG, **(config or load_config(root))}
    now = (now or datetime.now(ATHENS)).astimezone(ATHENS)
    if not config.get("enabled"):
        return {"skipped": "disabled"}
    if now.time() >= _hhmm(config["start_before"]):
        return {"skipped": "late"}
    if summary(root)["verdict"] == "stopped":
        return {"skipped": "pilot_stopped"}
    attempts = _attempts(root)
    task = pick_task(load_tasks(root), attempts)
    if task is None:
        return {"skipped": "no_task"}
    task = {**task, "previous_failure": previous_failure(attempts, task["id"])}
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
    # the checks (the whole suite) need their time too: the model must answer before it
    model_deadline = max(deadline - 60 * float(config["checks_minutes"]), time.time() + 60)
    out = attempt_fn(root, task, client, model, checks=default_checks(python, deadline), model_deadline=model_deadline,
                     context_tokens=int(config["num_ctx"]), answer_tokens=int(config["num_predict"]))
    record(root, out)
    write_report(root)
    return out


def render(result: dict[str, Any]) -> str:
    lines = ["# Κώδικας από τον Jarvis (πιλότος σε shadow)", "",
             "Ο Jarvis γράφει μικρές αλλαγές με τοπικό μοντέλο σε δικό του branch· τις ελέγχει το Claude· λες εσύ "
             "ναι ή όχι. Τίποτα δεν μπαίνει στο main χωρίς τα τρία βήματα.", "",
             f"Προσπάθειες {result['attempts']} (χωρίς κρίση {result['skipped']}) · πέρασαν τους ελέγχους "
             f"{result['checks_passed']} · ελέγχθηκαν από το Claude {result['reviewed']} · καθαρές {result['clean']} "
             f"από {result['judged']} που μετρούν · συμπέρασμα: **{VERDICT_GR[result['verdict']]}** (κρίση στις "
             f"{JUDGE_AT}, χρειάζονται {MIN_CLEAN} καθαρές).", ""]
    if result["waiting_review"]:
        lines.append("Ο κώδικας " + review_request(result["waiting_review"]) + ". Μετά τον έλεγχο (που μπορεί να τον "
                     "διορθώσει) έρχεται σε σένα για ναι ή όχι.")
    latest = result.get("latest") or {}
    if latest:
        speed = latest.get("speed") or {}
        lines.append(f"Τελευταία: {latest['task_id']} με {latest['model']}: {STATUS_GR.get(latest['status'], latest['status'])}"
                     f" · {latest.get('seconds')} s · ανάγνωση {speed.get('prompt_tokens')} tokens "
                     f"({speed.get('prompt_tps')}/s) · γράψιμο {speed.get('written_tokens')} tokens "
                     f"({speed.get('written_tps')}/s)" + (f" · {latest['detail']}" if latest.get("detail") else ""))
    for model, cell in result["by_model"].items():
        lines.append(f"- {model}: {cell['attempts']} προσπάθειες ({cell['skipped']} χωρίς κρίση), "
                     f"{cell['checks_passed']} πέρασαν τους ελέγχους, {cell['clean']} καθαρές")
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
