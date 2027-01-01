"""The day's reports in one phrase each, for the Control Center page Αναφορές (owner 2027-01-01).

Pure and read-only: every word comes from the texts the reports themselves wrote (daily_agent_report.py, sokratis_page.py,
paper_session_report.py, jarvis_report.py); what is not found there is unknown, never zero.
Design: ``docs/superpowers/specs/2027-01-01-control-center-reports-page-design.md``.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from symbol_summary import FIELD_GR, PLAYBOOK_GR, RISK_GR, TIER_GR

AGENTS = ("Babis", "Giannis", "Petros", "Yankos", "Periklis")
TO_GR = {"candidate": "σε υποψήφια", "watch": "σε παρακολούθηση", "manual_review": "σε ανθρώπινο έλεγχο", "reject": "σε απόρριψη"}
WORDS = {**{k: v for k, v in FIELD_GR.items() if "_" in k}, "roe": FIELD_GR["roe"], **PLAYBOOK_GR,
         "candidate": "υποψήφια", "watch": "παρακολούθηση",
         "manual_review": "ανθρώπινος έλεγχος", "reject": "απόρριψη", "insufficient_history": "λίγο ιστορικό",
         "playbook": "στρατηγική", "missing_data": "λείπουν στοιχεία", "passed": "πέρασε", "failed": "δεν πέρασε"}
TIERS = re.compile("|".join(map(re.escape, TIER_GR)))
# the fixed sentences Petros writes in English (petros_synthesis_agent.py)
SENTENCES = ((r"Giannis fundamental tier=([^=]+?) score=([\d.]+)\.", r"Ο Giannis: \1, \2."),
             (r"Missing fundamental fields reduce score by ([\d.]+)\.", r"Στοιχεία που λείπουν τού αφαίρεσαν \1."),
             (r"Catalyst evidence is mixed; both thesis directions remain open\.", "Ο καταλύτης δείχνει και προς τις δύο κατευθύνσεις."),
             (r"Catalyst direction is not established\.", "Άγνωστη η κατεύθυνση του καταλύτη."),
             (r"σιγουριά Low\b", "χαμηλή σιγουριά"), (r"σιγουριά Medium\b", "μέτρια σιγουριά"), (r"σιγουριά High\b", "υψηλή σιγουριά"))
CHANGED = re.compile(r"(\w+) -> (\w+): (\d+)")


def sections(markdown: str) -> dict[str, list[str]]:
    """The lines under every ``##`` title, by the title's first word."""
    found: dict[str, list[str]] = {}
    current: list[str] = []
    for line in markdown.splitlines():
        if line.startswith("## "):
            current = found.setdefault(line[3:].split()[0], [])
        else:
            current.append(line)
    return found


def in_greek(line: str) -> str:
    line = re.sub(r"κίνδυνος (Low|Medium|High)\b", lambda m: RISK_GR[m[1]].lower(), line)
    line = re.sub(r"πλευρά (buy|sell)\b", lambda m: "long" if m[1] == "buy" else "short", line)
    for written, said in SENTENCES:
        line = re.sub(written, said, line)
    line = TIERS.sub(lambda m: f"«{TIER_GR[m[0]]}»", line)
    line = re.sub(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)*\b", lambda m: WORDS.get(m[0], m[0].replace("_", " ")), line)
    return line.replace(" -> ", " → ")


def _count(n: int, one: str, many: str) -> str:
    return one if n == 1 else f"{n:,} {many}".replace(",", ".")


def _said(name: str, line: str, details: list[str]) -> tuple[str | None, str]:
    """What changed for one agent, from its line in the section of changes: the phrase and its explanation."""
    pair = re.search(r"(\d+) -> (\d+)", line)
    if name == "Babis":
        moves = re.search(r"μπήκαν (\d+), βγήκαν (\d+)", line)
        if not pair or not moves:
            return None, ""
        why = []
        for total, word, one, many in ((int(moves[1]), "μπήκε", "Μπήκε η", "Μπήκαν οι"), (int(moves[2]), "βγήκε", "Βγήκε η", "Βγήκαν οι")):
            names = [m[1] for d in details if (m := re.search(rf"- {word} \*\*([^*]+)\*\*", d))]
            if total and names:
                rest = f" και {total - len(names)} ακόμα" if total > len(names) else ""
                why.append(f"{one if total == 1 else many} {', '.join(names)}{rest}.")
            elif total:
                why.append(f"{'Μπήκαν' if word == 'μπήκε' else 'Βγήκαν'} {total}.")
        return _count(int(pair[2]), "1 εταιρεία", "εταιρείες"), " ".join(why) or "Οι ίδιες με πριν."
    if name in ("Yankos", "Periklis"):
        return (_count(int(pair[2]), "1 υποψήφια", "υποψήφιες"), f"Την προηγούμενη νύχτα {pair[1]}.") if pair else (None, "")
    changed = re.search(r": (\d+) (?:εταιρείες|αποφάσεις) άλλαξαν", line)
    if not changed:
        return None, ""
    n = int(changed[1])
    if name == "Giannis":
        return (_count(n, "1 εταιρεία άλλαξε κατηγορία", "εταιρείες άλλαξαν κατηγορία") if n else "Καμία εταιρεία δεν άλλαξε κατηγορία"), ""
    where: Counter[str] = Counter()
    for _old, new, times in CHANGED.findall(line):
        where[new] += int(times)
    rest = n - sum(where.values())
    why = [f"{times} {TO_GR.get(new, in_greek(new))}" for new, times in where.items()] + ([f"{rest} αλλού"] if rest > 0 else [])
    return (_count(n, "1 απόφαση άλλαξε", "αποφάσεις άλλαξαν") if n else "Καμία απόφαση δεν άλλαξε"), ", ".join(why) + ("." if why else "")


def research(markdown: str) -> dict[str, Any]:
    found = sections(markdown)
    changes = found.get("Αλλαγές") or []
    status = re.search(r"Κατάσταση run: (\w+)", markdown)
    unfinished = bool(status and status[1] in ("failed", "interrupted", "stopped_by_owner"))
    agents = []
    for name in AGENTS:  # an unfinished night compares with nothing: its zeros are not news
        start = None if unfinished else next((i for i, line in enumerate(changes) if line.startswith((f"- {name}:", f"- Shortlist {name}:"))), None)
        details: list[str] = []
        if start is not None:
            for line in changes[start + 1:]:
                if not line.startswith("  "):
                    break
                details.append(line)
        said, why = _said(name, changes[start], details) if start is not None else (None, "")
        text = [*(line.strip() for line in details), "", *(found.get(name) or [])]
        # a trader's own line names who came and who left
        if start is not None and name in ("Yankos", "Periklis"):
            text.insert(0, "- " + changes[start].split("· ", 1)[-1].replace("νέοι:", "νέοι (έως 8):").replace("έφυγαν:", "έφυγαν (έως 8):"))
        agents.append({"agent": name, "said": said, "why": why, "text": in_greek("\n".join(text)).strip()})
    petros = re.search(r"- Petros: (\d+) αποφάσεις άλλαξαν", "\n".join(changes))
    if unfinished:
        said = "Δεν ολοκληρώθηκε"
    elif petros:
        n = int(petros[1])
        said = "Ο Petros δεν άλλαξε γνώμη" if n == 0 else f"Ο Petros άλλαξε γνώμη {'1 φορά' if n == 1 else f'{n} φορές'}"
    else:
        said = "Άγνωστο τι άλλαξε"
    return {"said": said, "agents": agents, "markdown": markdown}


def sokratis(markdown: str) -> dict[str, Any]:
    proven = re.findall(r"Αποδεδειγμένα για τον ίδιο: ([^.\n]+)\.", markdown)
    if not proven or "άγνωστο" in proven:
        said = "Άγνωστο αν κάποιο μάθημα αποδείχθηκε"
    else:
        n = sum(int(p) for p in proven if p.isdigit())
        said = "Κανένα μάθημα αποδεδειγμένο ακόμα" if n == 0 else _count(n, "1 αποδεδειγμένο μάθημα", "αποδεδειγμένα μαθήματα")
    return {"said": said, "markdown": markdown}


def session(markdown: str, report: dict[str, Any] | None) -> dict[str, Any]:
    entered = ((report or {}).get("entries") or {}).get("total")
    closed = ((report or {}).get("day_result") or {}).get("positions")
    came = "Άγνωστο πόσες θέσεις μπήκαν" if entered is None else {0: "Δεν μπήκε καμία θέση", 1: "Μπήκε 1 θέση"}.get(entered, f"Μπήκαν {entered} θέσεις")
    left = "άγνωστο πόσες έκλεισαν" if closed is None else {0: "δεν έκλεισε καμία", 1: "έκλεισε 1"}.get(closed, f"έκλεισαν {closed}")
    return {"said": f"{came}, {left}", "markdown": markdown}


def jarvis(markdown: str, latest: bool) -> dict[str, Any]:
    """``waits`` only on the latest day: an older report says what waited then."""
    waiting = re.search(r"Περιμένουν εσένα (\d+) (είδος|είδη)", markdown)
    if waiting:
        one = waiting[1] == "1"
        verb = ("Περιμένει" if one else "Περιμένουν") if latest else ("Περίμενε" if one else "Περίμεναν")
        return {"said": f"{verb} εσένα {waiting[1]} {'είδος' if one else 'είδη'} αποφάσεων", "waits": latest, "markdown": markdown}
    empty = "Τίποτα δεν περιμένει εσένα" in markdown or "Δεν περιμένει τίποτα" in markdown
    return {"said": "Τίποτα δεν περίμενε εσένα" if empty else "Άγνωστο αν κάτι περίμενε εσένα", "waits": False, "markdown": markdown}
