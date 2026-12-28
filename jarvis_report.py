"""Jarvis's daily report: the pass record rendered as Greek markdown (for the owner) plus JSON (for the page)."""
from __future__ import annotations

from typing import Any

import sokratis_suggestions

SECTIONS = ("Τι περιμένει από σένα", "Νυχτερινό run", "Συνεδρία", "Τι πήγε στραβά", "Έλεγχοι", "Η εικόνα του οικοσυστήματος", "Τι έμαθα",
            "Τι άλλαξα μόνος μου (AUTO)", "Αποφάσεις σου που εφάρμοσα", "Προτάσεις που περιμένουν απόφαση")
RESULTS_TITLE = "Αποτελέσματα εταιρειών"  # after the session; apart, because SECTIONS is read by position
ACTION_GR = {"lowered": "μείωσα", "raised": "αύξησα", "undone": "αναίρεσα"}
PROBLEM_STEP_STATES = {"failed", "missing"}
PROBLEM_CHECK_STATES = {"failed", "timeout"}
STATE_GR = {"ok": "εντάξει", "failed": "απέτυχε", "missing": "λείπει", "running": "τρέχει ακόμα",
            "unknown": "άγνωστο", "ready": "έτοιμο για κρίση", "waiting": "μαζεύει δείγμα",
            "needs_lab": "χρειάζεται εργαστήριο", "timeout": "ξεπέρασε τον χρόνο", "skipped_budget": "αναβλήθηκε (χρόνος)"}
DIAGNOSIS_GR = {"rate_limit": "όριο αιτήσεων παρόχου", "traceback": "σφάλμα Python", "start_failure":
                "τα Windows δεν ξεκίνησαν το πρόγραμμα (0xC0000142)", "not_started": "το run δεν ξεκίνησε",
                "interrupted": "το run διακόπηκε"}


def _base(item: dict[str, Any]) -> str:
    rate = item.get("base_loss_rate_pct")
    return "άγνωστο" if rate is None else f"{rate}%"


def _steps_lines(section: dict[str, Any] | None, missing: str) -> list[str]:
    if not section:
        return [f"- άγνωστο: {missing}"]
    if section.get("error"):
        return [f"- άγνωστο: το κομμάτι απέτυχε ({section['error']})"]
    lines = []
    for step in section.get("steps") or []:
        line = f"- **{STATE_GR.get(step['state'], step['state'])}**: {step['detail']}"
        if step.get("diagnosis"):
            line += f" ({DIAGNOSIS_GR.get(step['diagnosis'], step['diagnosis'])})"
        lines.append(line)
    return lines or [f"- άγνωστο: {missing}"]


def _problems(sections: dict[str, Any]) -> list[str]:
    out = []
    for key in ("nightly", "session"):
        section = sections.get(key) or {}
        for step in section.get("steps") or []:
            if step["state"] in PROBLEM_STEP_STATES:
                text = step["detail"]
                if step.get("diagnosis"):
                    text += f" ({DIAGNOSIS_GR.get(step['diagnosis'], step['diagnosis'])})"
                out.append(text)
    for result in (sections.get("checks") or {}).get("results") or []:
        if result["state"] in PROBLEM_CHECK_STATES:
            out.append(f"έλεγχος {result['id']}: {result['detail']}")
    for key, section in sections.items():
        if isinstance(section, dict) and section.get("error"):
            out.append(f"το κομμάτι «{key}» του Jarvis απέτυχε: {section['error']}")
    handoff = sections.get("handoff") or {}
    if handoff.get("state") == "mixed":
        parts = "; ".join(f"{rid}: {', '.join(names)}" for rid, names in (handoff.get("runs") or {}).items())
        out.append(f"τα αρχεία της έρευνας που διαβάζει η συνεδρία είναι από διαφορετικά runs ({parts})")
    results = sections.get("results") or {}
    if results.get("below_bar"):
        right = results["accuracy"]
        out.append(f"ο αναγνώστης των αποτελεσμάτων είναι κάτω από το όριο: {right['right']} από {right['compared']} νούμερα "
                   f"σωστά ({right['right_pct']}%, όριο {results['bar_pct']}%) - οι εξηγήσεις σταμάτησαν")
    for change in (sections.get("release") or {}).get("changes") or []:
        out.append(f"η έκδοση (ό,τι φτάνει στις εντολές) άλλαξε μέσα στην περίοδο {sections['release'].get('period')} "
                   f"στις {str(change['at'])[:10]}: {', '.join(change['files']) or 'άγνωστα αρχεία'} - οι μετρήσεις "
                   "χωρίζονται πριν / μετά")
    for change in (sections.get("release") or {}).get("library_changes") or []:
        packages = ", ".join(f"{c['package']} {c['from']} -> {c['to']}" for c in change.get("packages") or [])
        out.append(f"βιβλιοθήκες που τροφοδοτούν τις εντολές άλλαξαν μέσα στην περίοδο "
                   f"{sections['release'].get('period')} στις {str(change['at'])[:10]}: {packages or 'άγνωστα πακέτα'}"
                   " - το release_id δεν αλλάζει· η ημερομηνία δείχνει από πού κρίνονται χωριστά οι μετρήσεις που "
                   "εξαρτώνται από αυτές τις βιβλιοθήκες")
    for item in (sections.get("applied") or {}).get("items") or []:
        if item.get("result") != "applied":
            out.append(f"η απόφασή σου «{item.get('title')}» "
                       + ("εφαρμόστηκε μόνο εν μέρει" if item.get("result") == "partly" else "δεν εφαρμόστηκε"))
    return out


def _learning_lines(section: dict[str, Any] | None) -> list[str]:
    if not section:
        return ["- άγνωστο: δεν έτρεξε η μάθηση σε αυτό το πέρασμα"]
    if section.get("error"):
        return [f"- άγνωστο: η μάθηση απέτυχε ({section['error']})"]
    lines = []
    if section.get("status") == "not_enough_data":
        lines.append(f"- Λίγα δεδομένα ακόμα: {section.get('sessions')} συνεδρίες, χρειάζονται "
                     f"{section.get('minimum_sessions')}.")
    for rule in section.get("rules") or []:
        lines.append(f"- Νέος κανόνας σε αναμονή (τον διδάσκει ο Sokratis): {rule['criterion_id']} — εκπαίδευση {rule['train']['losses']}/"
                     f"{rule['train']['n']} χαμένες, έλεγχος {rule['test']['losses']}/{rule['test']['n']}")
    for item in section.get("follow") or []:
        lines.append(f"- Παρακολούθηση {item['criterion_id']}: {item['verdict']} "
                     f"({item.get('losses')}/{item.get('n')} χαμένες μετά το {item.get('shadow_since')}"
                     f" · οι άλλες των ίδιων συνεδριών {_base(item)} · {item.get('sessions')}/"
                     f"{item.get('minimum_sessions')} συνεδρίες)")
    if not lines:
        lines.append(f"- Τίποτα νέο ({section.get('sessions', 'άγνωστο')} συνεδρίες εξετάστηκαν).")
    return lines


GROUP_TEXTS = 5  # lessons named in the report for a grouped proposal


def _ecosystem_lines(section: dict[str, Any] | None) -> list[str]:
    if not section:
        return ["- άγνωστο: δεν διαβάστηκε η εικόνα του οικοσυστήματος"]
    if section.get("error"):
        return [f"- άγνωστο: το κομμάτι απέτυχε ({section['error']})"]
    lines = []
    market = section.get("market")
    if market:
        lines.append(f"- Αγορά ({market.get('session') or 'άγνωστο'}): τάση {market.get('trend') or 'άγνωστο'}, "
                     f"διάθεση {market.get('mood') or 'άγνωστο'}. {market.get('paragraph') or ''}".rstrip())
    else:
        lines.append("- Αγορά: άγνωστο (δεν υπάρχει output/market_state_latest.json)")
    lessons = section.get("lessons")
    if lessons:
        counts = lessons.get("by_verdict") or {}
        lines.append(f"- Διδάγματα του paper learning σε shadow: {counts.get('collecting', 0)} μαζεύουν δείγμα, "
                     f"{counts.get('confirmed', 0)} επιβεβαιώθηκαν, {counts.get('not_confirmed', 0)} δεν επιβεβαιώθηκαν"
                     + (f", {counts['same_direction']} δείχνουν ακόμα την ίδια κατεύθυνση αλλά όχι καθαρά (συνεχίζουν)"
                        if counts.get("same_direction") else "")
                     + (f", {counts['own_test']} κρίνονται από το δικό τους τεστ" if counts.get("own_test") else "") + ".")
        for item in lessons.get("closest") or []:
            lines.append(f"  - πιο κοντά σε ετυμηγορία: {item.get('proposed_change')} "
                         f"({item.get('sessions_after')}/{item.get('minimum_sessions')} συνεδρίες"
                         + (f", {item.get('records_after')}/{item['minimum_records']} εγγραφές"
                            if item.get("minimum_records") else "") + ")")
    else:
        lines.append("- Διδάγματα σε shadow: άγνωστο (δεν υπάρχει η αξιολόγηση του paper learning)")
    if "in_shadow" in section:  # owner 2026-12-07: every new lesson goes straight to shadow
        shadow = section.get("in_shadow")
        if shadow is None:
            lines.append("- Όλα τα διδάγματα σε shadow: άγνωστο (δεν διαβάζεται το data/market_intel.db)")
        else:
            parts = ", ".join(f"{task} {n}" for task, n in sorted(shadow.items()))
            lines.append(f"- Όλα τα διδάγματα σε shadow: {sum(shadow.values())}" + (f" ({parts})" if parts else "")
                         + ". Τα νέα μπαίνουν απευθείας· δεν αλλάζουν καμία εντολή, και η αποδοχή είναι δική σου.")
    if "waiting_lessons" in section:
        waiting = section.get("waiting_lessons")
        if waiting is None:
            lines.append("- Διδάγματα σε αναμονή: άγνωστο (δεν διαβάζεται το data/market_intel.db)")
        elif waiting:
            parts = ", ".join(f"{task} {n}" for task, n in sorted(waiting.items()))
            lines.append(f"- Διδάγματα σε αναμονή: {sum(waiting.values())} ({parts}). Όσα γύρισαν σε αναμονή με δική "
                         "σου απόφαση· δεν μετριούνται.")
    return lines


def _release_lines(section: dict[str, Any] | None) -> list[str]:
    """Owner 2026-11-18 (ADR-002): the release of what reaches orders, and whether it changed inside the period."""
    if not section:
        return []
    if section.get("error"):
        return [f"- Έκδοση: άγνωστο ({section['error']})"]
    changes = (section.get("changes") or []) + (section.get("library_changes") or [])
    where = (f"στην περίοδο {section.get('period')} ({section.get('start')} έως {section.get('end')}): "
             + ("καμία αλλαγή" if not changes else f"{len(changes)} αλλαγές (δες «Τι πήγε στραβά»)"))
    return [f"- Έκδοση (ό,τι φτάνει στις εντολές): {section.get('release_id') or 'άγνωστο'}; {where}."]


def _sokratis_lines(section: dict[str, Any] | None) -> list[str]:
    """Owner 2026-11-30: what Sokratis proposed to the traders today, and how his proposals have done (measured on a
    5-session hold, one observation per session, out of sample). Proposals only: nothing reads them."""
    if not section:
        return []
    if section.get("error"):
        return [f"- Προτάσεις του Sokratis: άγνωστο ({section['error']})"]
    lines = []
    today = section.get("today")
    if today:
        lines.append(f"- Ο Sokratis προτείνει για τη συνεδρία {today['session_date']}: {today['with_suggestions']} από "
                     f"{today['candidates']} υποψήφιους έχουν πρόταση (output/sokratis/suggestions_latest.md); "
                     f"{today['pending_on_later_data']} ακόμα εξαρτώνται από το pre-open.")
        if today.get("watch"):  # owner 2026-12-01: the watch ideas too, for learning only
            with_watch = today.get("watch_with_suggestions")
            lines.append(f"- Και {'άγνωστο' if with_watch is None else with_watch} από {today['watch']} ιδέες watch έχουν "
                         "πρόταση: μόνο για μάθηση, καταγράφονται και μετριούνται χωριστά.")
        never = today.get("lessons_never_applicable") or {}
        if never:  # a lesson on a field no record carries: say so, never count it as waiting (2026-12-01)
            lines.append("- Διδάγματα του Sokratis που δεν εφαρμόζονται ποτέ, γιατί το πεδίο τους δεν καταγράφεται: "
                         + ", ".join(f"{field} ({n})" for field, n in never.items()) + ".")
    traders = section.get("traders_today")
    if traders:
        accepted = ", ".join(f"{t} {n}" for t, n in traders["proven"].items())
        lines.append(f"- Οι traders διαβάζουν τις προτάσεις ({'πρόβα ως τις 18/12' if traders['mode'] == 'rehearsal' else 'πρόβα μέχρι να συνδεθεί'}): "
                     f"προτάσεις που έχει αποδεχθεί ο καθένας γιατί αποδείχθηκαν σωστές γι' αυτόν: {accepted}; "
                     f"σήμερα θα άλλαζαν κάτι σε {traders['followed']} υποψήφιους (output/trader_advice/decisions_latest.md).")
    for trader, row in (section.get("traders_measured") or {}).items():
        avoid, hold = row.get("avoid") or {}, row.get("hold") or {}
        if avoid.get("acted_minus_rest_pct") is not None or hold.get("gain_pct") is not None:
            lines.append(f"- {trader}, οι δικές του αποφάσεις στην πρόβα: όσα θα απέφευγε "
                         f"{avoid.get('acted_minus_rest_pct') if avoid.get('acted_minus_rest_pct') is not None else 'άγνωστο'} "
                         f"μονάδες/μέρα έναντι των υπολοίπων ({avoid.get('sessions')} συνεδρίες); η κράτηση που θα "
                         f"σχεδίαζε {hold.get('gain_pct') if hold.get('gain_pct') is not None else 'άγνωστο'} "
                         f"({hold.get('sessions')} συνεδρίες).")
    measured = section.get("measured") or {}
    for action, word, good in (("avoid", "«απόφυγε»", "χειρότερα"), ("prefer", "«προτίμησε»", "καλύτερα")):
        m = measured.get(action) or {}
        diff = m.get("mean_daily_difference_pct")
        if diff is None:
            lines.append(f"- Προτάσεις {word} του Sokratis: δεν έχουν μετρηθεί ακόμα.")
            continue
        verdict = sokratis_suggestions.verdict(action, m)
        lines.append(f"- Όσα ο Sokratis θα έλεγε {word} πήγαν {diff:+.2f} μονάδες τη μέρα έναντι των υπολοίπων της ίδιας στρατηγικής "
                     f"({m.get('sessions')} συνεδρίες, {_compared(m)}): "
                     + (f"η πρόταση βγαίνει σωστή (πήγαν {good})." if verdict == "right" else
                        "η πρόταση δεν βγαίνει σωστή ως τώρα." if verdict == "wrong" else
                        sokratis_suggestions.VERDICT_GR[verdict] + "."))
    return lines + _watch_lines(section.get("measured_watch"))


def _compared(cell: dict[str, Any]) -> str:
    """How many of the flagged ideas had one like them to be compared with (owner 2026-12-28): a proposal that flags a
    whole strategy leaves nothing to compare inside it."""
    if cell.get("ideas_compared") is None:
        return f"{cell.get('ideas')} ιδέες"
    return f"{cell['ideas_compared']} από {cell.get('ideas')} ιδέες είχαν όμοιες για σύγκριση"


def _watch_lines(watch: dict[str, Any] | None) -> list[str]:
    """Owner 2026-12-01: the same measure on the watch ideas, apart from the candidates' (never mixed)."""
    if not watch:
        return []
    if watch.get("error"):
        return [f"- Ιδέες watch του Sokratis: άγνωστο ({watch['error']})"]
    def count(key: str) -> Any:
        return "άγνωστο" if watch.get(key) is None else watch[key]

    head = (f"- Ιδέες watch (χωριστά): καταγεγραμμένες {count('recorded')} σε {count('sessions')} "
            f"συνεδρίες, μετρημένες {count('measured')}")
    parts = []
    for action, word, good in (("avoid", "«απόφυγε»", "χειρότερα"), ("prefer", "«προτίμησε»", "καλύτερα")):
        diff = (watch.get(action) or {}).get("mean_daily_difference_pct")
        if diff is not None:
            verdict = sokratis_suggestions.verdict(action, watch[action])
            parts.append(f"{word} {diff:+.2f} μονάδες/μέρα σε {(watch.get(action) or {}).get('sessions')} συνεδρίες "
                         + (f"(σωστή, πήγαν {good})" if verdict == "right" else "(όχι σωστή ως τώρα)"
                            if verdict == "wrong" else f"({sokratis_suggestions.VERDICT_GR[verdict]})"))
    return [head + ("; " + "; ".join(parts) if parts else "; δεν έχουν μετρηθεί ακόμα (θέλουν 5 συνεδρίες)") + "."]


def _handoff_lines(section: dict[str, Any] | None) -> list[str]:
    """Owner 2026-11-18 (ADR-002): the research files the session reads, from one run or not."""
    if not section:
        return []
    if section.get("error"):
        return [f"- Αρχεία έρευνας: άγνωστο ({section['error']})"]
    state = section.get("state")
    if state == "one_run":
        return [f"- Αρχεία έρευνας για τη συνεδρία: όλα από το run {section.get('run_id')}."]
    if state == "mixed":
        return ["- Αρχεία έρευνας για τη συνεδρία: από διαφορετικά runs (δες «Τι πήγε στραβά»)."]
    return [f"- Αρχεία έρευνας για τη συνεδρία: άγνωστο για {', '.join(section.get('unknown') or []) or 'όλα'}."]


CODER_VERDICT_GR = {"collecting": "μαζεύει δείγμα", "may_take_more": "μπορεί να πάρει περισσότερα (απόφαση δική σου)",
                    "stopped": "σταμάτησε μόνος του"}


def _coder_lines(section: dict[str, Any] | None) -> list[str]:
    """Owner 2026-12-03: the pilot where Jarvis writes code with a local model and Claude reviews it."""
    if not section:
        return []
    if section.get("error"):
        return [f"- Κώδικας από τον Jarvis (πιλότος): άγνωστο ({section['error']})"]
    lines = [f"- Κώδικας από τον Jarvis (πιλότος): {section.get('attempts')} προσπάθειες · πέρασαν τους ελέγχους "
             f"{section.get('checks_passed')} · ελέγχθηκαν από το Claude {section.get('reviewed')} · καθαρές "
             f"{section.get('clean')} · {CODER_VERDICT_GR.get(section.get('verdict'), section.get('verdict'))}."]
    if section.get("waiting_review"):
        import jarvis_coder
        lines.append("  - " + jarvis_coder.review_request(section["waiting_review"]))
    latest = section.get("latest") or {}
    if latest:
        speed = latest.get("speed") or {}
        pace = (f" ({latest.get('seconds')} s, γράψιμο {speed.get('written_tokens')} tokens με "
                f"{speed.get('written_tps')}/s)") if speed.get("written_tokens") else ""
        lines.append(f"  - τελευταία: {latest.get('task_id')} με {latest.get('model')}: {latest.get('status')}{pace}")
    return lines


def render(record: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    sections = record.get("sections") or {}
    problems = _problems(sections)
    proposals = (sections.get("proposals") or {}).get("open") or []
    out = [f"# Jarvis — αναφορά {record.get('day', 'άγνωστο')}", "",
           f"Πέρασμα: {record.get('kind', 'άγνωστο')}, {record.get('finished_at') or record.get('started_at') or ''}", ""]
    owner = sections.get("owner") or {}
    out += [f"## {SECTIONS[0]}", f"- {owner.get('story') or 'άγνωστο: δεν διαβάστηκε τι περιμένει από σένα'}", ""]
    out += [f"## {SECTIONS[1]}", *_steps_lines(sections.get("nightly"), "δεν διαβάστηκε η κατάσταση του nightly"), ""]
    session = sections.get("session")
    out += [f"## {SECTIONS[2]}"]
    if session and session.get("weekend"):
        out += ["- Σαββατοκύριακο: δεν υπάρχει συνεδρία."]
    else:
        out += _steps_lines(session, "δεν διαβάστηκε η συνεδρία")
    results = sections.get("results")
    if results:  # owner 2026-12-23; older records have none
        out += ["", f"## {RESULTS_TITLE}", *([f"- άγνωστο: το κομμάτι απέτυχε ({results['error']})"]
                                             if results.get("error") else results["lines"])]
    out += ["", f"## {SECTIONS[3]}", *([f"- {p}" for p in problems] or ["- Τίποτα."]), ""]
    checks = sections.get("checks")
    out += [f"## {SECTIONS[4]}"]
    if not checks:
        out += ["- άγνωστο: δεν έτρεξαν οι έλεγχοι"]
    elif checks.get("error"):
        out += [f"- άγνωστο: οι έλεγχοι απέτυχαν ({checks['error']})"]
    else:
        results = checks.get("results") or []
        out += [f"- **{r.get('title') or r['id']}**: {STATE_GR.get(r['state'], r['state'])}"
                + (f" — «{r['verdict']}»" if r.get("verdict") not in (None, "refreshed") else "")
                + (f" ({r['detail']})" if r.get("detail") else "") for r in results] or ["- Κανένας έλεγχος δεν ήταν σε προθεσμία."]
    out += ["", f"## {SECTIONS[5]}", *_ecosystem_lines(sections.get("ecosystem")), *_release_lines(sections.get("release")),
            *_handoff_lines(sections.get("handoff")), *_sokratis_lines(sections.get("sokratis")),
            *_coder_lines(sections.get("coder")),
            ""]
    out += [f"## {SECTIONS[6]}", *_learning_lines(sections.get("learning")), ""]
    tuning = sections.get("tuning") or {}
    changes = tuning.get("changes") or []
    out += [f"## {SECTIONS[7]}"]
    if tuning.get("error"):
        out += [f"- άγνωστο: η ρύθμιση απέτυχε ({tuning['error']})"]
    out += [f"- {ACTION_GR.get(c.get('action'), c.get('action'))} το {c.get('setting')}: {c.get('old')} → {c.get('new')} "
            f"({c.get('reason')})" for c in changes] or ["- Τίποτα (μόνο ρυθμίσεις της συζήτησης μπορούν να αλλάξουν μόνες τους)."]
    applied = sections.get("applied") or {}
    out += ["", f"## {SECTIONS[8]}"]
    if applied.get("error"):
        out += [f"- άγνωστο: η εφαρμογή απέτυχε ({applied['error']})"]
    for item in applied.get("items") or []:
        rows = item.get("lessons") or []
        done = [x for x in rows if x["result"] == "applied"]
        if len(rows) > GROUP_TEXTS:  # a group: how many moved, and every one that did not
            lessons = ", ".join([f"{len(done)} από {len(rows)} διδάγματα → {rows[0]['to']}"]
                                + [f"{x['lesson_id']} (δεν έγινε: {x.get('why')})" for x in rows if x["result"] != "applied"])
        else:
            lessons = ", ".join(f"{x['lesson_id']} → {x['to']}" + ("" if x["result"] == "applied" else f" (δεν έγινε: {x.get('why')})")
                                for x in rows)
        word = {"applied": "εφαρμόστηκε", "partly": "εφαρμόστηκε εν μέρει"}.get(item["result"], "δεν εφαρμόστηκε")
        out += [f"- {word}: {item['title']} ({lessons})"]
    if not applied.get("items") and not applied.get("error"):
        out += ["- Τίποτα (εφαρμόζω μόνο ό,τι είπες «ναι» στο Κέντρο Ελέγχου)."]
    out += ["", f"## {SECTIONS[9]}"]
    if not proposals:
        out += ["- Καμία."]
    for p in proposals:
        shown = dict(p.get("evidence") or {})
        if p.get("source") == "paper_learning_group":  # many lessons, one question: a few texts, not every id
            texts = [str(t) for t in shown.get("texts") or []]
            shown = {k: shown.get(k) for k in ("verdict", "lessons", "file")}
            shown["π.χ."] = " / ".join(texts[:GROUP_TEXTS]) + (f" (+{len(texts) - GROUP_TEXTS}, όλα στη σελίδα Jarvis)"
                                                               if len(texts) > GROUP_TEXTS else "")
        evidence = ", ".join(f"{k}: {v}" for k, v in sorted(shown.items()))
        out += [f"- **{p['title']}** — {p.get('change') or ''}", f"  - στοιχεία: {evidence or 'άγνωστο'}"]
    out.append("")
    data = {**record, "problems": len(problems), "problem_lines": problems, "open_proposals": len(proposals)}
    return "\n".join(out), data
