"""Pending board (owner 2026-12-28): what is open for each agent, in one page of the Control Center.

Each desk (the orchestrator conversation of an agent, skill ``agent-desk``) writes its own list; the Control Center only
reads them. One file per desk, so two desks never write the same file. Development notes for the owner: no agent,
score, limit or order reads them, and an answer is given in the desk's conversation, never here.

    pending_board.py show
    pending_board.py write babis list.json     # {"session": "local_...", "items": [{"kind": "yes", "title": "..."}]}

A desk that never wrote a list is "missing", not empty: unknown stays unknown.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parent
FOLDER = Path("data") / "pending_board"
DESKS = {"babis": "Babis", "fundamentals": "Giannis, Petros, τομείς", "traders": "Yankos, Periklis", "sokratis": "Sokratis",
         "control": "Miltos, Koulis, Thymios", "jarvis": "Jarvis", "runs": "Runs", "debug": "Debug",
         "architecture": "Αρχιτεκτονική, Κέντρο Ελέγχου"}
# yes = waits for the owner now, doing = he said yes and it is being prepared, date = something comes on a day,
# later = a decision put off, open = runs without him, next = what the desk proposes
KINDS = ("yes", "doing", "date", "later", "open", "next")
LIMITS = {"title": 300, "note": 800, "when": 80}
MAX_ITEMS = 60
SESSION = re.compile(r"^local_[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")


def main_checkout(folder: Path) -> Path:
    """The main checkout of a git worktree: the lists live there, where the Control Center runs."""
    pointer = folder / ".git"
    if pointer.is_file():
        target = Path(pointer.read_text(encoding="utf-8").partition("gitdir:")[2].strip())
        if target.parent.name == "worktrees" and target.parent.parent.name == ".git":
            return target.parent.parent.parent
    return folder


def check_item(item: Any) -> dict[str, str]:
    if not isinstance(item, dict) or set(item) - {"kind", "title", "note", "when", "day"}:
        raise ValueError(f"an item holds only kind, title, note, when, day: {item!r}")
    if any(not isinstance(v, str) for v in item.values()):
        raise ValueError(f"every value of an item is text: {item!r}")
    clean = {k: v.strip() for k, v in item.items() if v.strip()}
    if clean.get("kind") not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}: {item!r}")
    if not clean.get("title"):
        raise ValueError(f"an item needs a title: {item!r}")
    for key, limit in LIMITS.items():
        if len(clean.get(key, "")) > limit:
            raise ValueError(f"{key} is longer than {limit} characters: {clean['title'][:60]!r}")
    if clean["kind"] == "date" and not clean.get("when"):
        raise ValueError(f"a date item says when: {clean['title'][:60]!r}")
    if "day" in clean:
        date.fromisoformat(clean["day"])  # ValueError when it is not YYYY-MM-DD
    return clean


def check(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError("a list is {\"items\": [...]} with an optional \"session\"")
    if len(payload["items"]) > MAX_ITEMS:
        raise ValueError(f"at most {MAX_ITEMS} items per desk")
    session = payload.get("session")
    if session is not None and not (isinstance(session, str) and SESSION.match(session)):
        raise ValueError("session is the conversation's local_ id")
    return {"session": session, "items": [check_item(i) for i in payload["items"]]}


def write(root: Path, desk: str, payload: Any) -> Path:
    """Replace one desk's list. A bad list is refused whole and the old one stays."""
    if desk not in DESKS:
        raise ValueError(f"unknown desk {desk!r}: one of {', '.join(DESKS)}")
    record = {"updated_at": datetime.now().astimezone().isoformat(timespec="seconds"), **check(payload)}
    path = root / FOLDER / f"{desk}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporary, path)
    return path


def read(root: Path) -> dict[str, Any]:
    desks = []
    for key, label in DESKS.items():
        desk: dict[str, Any] = {"key": key, "label": label, "state": "missing", "updated_at": None, "session": None, "items": []}
        try:
            raw = json.loads((root / FOLDER / f"{key}.json").read_text(encoding="utf-8"))
            desk.update(check(raw), state="ok", updated_at=raw.get("updated_at"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            desk["state"] = "unreadable"
        desks.append(desk)
    return {"desks": desks, "waiting": sum(1 for d in desks for i in d["items"] if i["kind"] == "yes")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", type=Path, default=main_checkout(ROOT), help="the main checkout (found by itself)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show")
    writer = commands.add_parser("write")
    writer.add_argument("desk", choices=list(DESKS))
    writer.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    if args.command == "show":
        print(json.dumps(read(args.root), ensure_ascii=False, indent=1))
        return 0
    try:
        path = write(args.root, args.desk, json.loads(args.file.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError) as error:
        print(f"[PENDING] refused, the old list stays: {error}", file=sys.stderr)
        return 2
    print(f"[PENDING] written: {path}")
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
