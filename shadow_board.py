"""Shadow page of the Control Center (owner 2026-12-31): everything the ecosystem measures without letting it change
an order, in one place and in plain Greek.

Read-only. It reads what already exists and computes no verdict of its own:

* the experiments: ``jarvis_checks.json`` with the result file each check names (the verdict is the file's);
* the five experiments of the first measurement period (``period_experiments_latest.json``);
* the strategies that send no order (``paper_session.shadow_only_strategies``) with their ideas' five-session hold;
* the lessons followed in shadow (``shadow_follow`` of the paper-learning evaluation), counted.

A file that is missing or cannot be read says so; a value it does not hold stays unknown, never zero. A check of the
registry this page has no words for is still listed, with its own title, so a new shadow is never hidden.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
import json
from pathlib import Path
from typing import Any, Callable

EVALUATION = Path("output") / "paper_learning" / "evaluation_latest.json"
PERIOD = Path("output") / "paper_learning" / "period_experiments_latest.json"

COLLECTING = {"collecting", "insufficient_sample"}
NO_GAIN = {"no clear gain", "no clear difference", "no_clear_difference", "live stop did better"}
BETTER = {"veto_would_help", "the opposite entry would have helped", "class stop did better", "re-entry would have helped",
          "the exit locked in more", "v2 ordered better", "v2 gate did better", "candidates only did better",
          "ordered better", "a limit did better", "v2 split did better", "extension exit hurts", "blocked did better",
          "same_slot_better", "news-flagged did better", "news-flagged did worse", "passes", "passed"}
# checks of the registry that are not experiments: reviews, refreshes; the P1 experiments are listed one by one
NOT_EXPERIMENTS = {"exit_lab_horizon", "agents_weekly_review", "babis_weekly_review", "petros_weekly_review",
                   "giannis_weekly_review", "period_experiments_p1"}


def points(value: Any) -> str:
    """A signed number of percentage points with a Greek comma; unknown stays unknown."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "άγνωστο"
    return f"{value:+.2f}".replace(".", ",")


def _read(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _dig(value: Any, *keys: str) -> Any:
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _known(*values: Any) -> bool:
    return all(isinstance(v, (int, float)) for v in values)


# Each reader returns what the file says so far: now (a sentence, or None), have / need / unit (the sample).
def _debate(d: dict) -> dict:
    yes, no = _dig(d, "judgement", "support", "mean"), _dig(d, "judgement", "oppose", "mean")
    return {"now": f"Όσες ιδέες στήριξε πήγαν {points(yes)} μονάδες έναντι της αγοράς, όσες αποδοκίμασε {points(no)}."
            if _known(yes, no) else None, "have": _dig(d, "judgement", "sessions"), "need": 10, "unit": "συνεδρίες"}


def _flip(d: dict) -> dict:
    row = _dig(d, "summary", f"gated · stop · {d.get('registered_horizon')}") or {}
    mean = row.get("mean_excess_pct")
    return {"now": f"Η αντίθετη θέση πήγε {points(mean)} μονάδες έναντι της αγοράς." if _known(mean) else None,
            "have": row.get("known"), "need": None, "unit": "περιπτώσεις"}


def _news(d: dict) -> dict:
    gap = _dig(d, "registered", "mean_daily_difference_pct")
    return {"now": f"Μετοχές με σημαντική είδηση έναντι των άλλων: {points(gap)} μονάδες." if _known(gap) else None,
            "have": _dig(d, "registered", "sessions"), "need": None, "unit": "συνεδρίες"}


def _volume(d: dict) -> dict:
    gap = _dig(d, "test", "mean_difference")
    return {"now": f"Διαφορά ανάμεσα στους δύο τρόπους: {points(gap)} μονάδες." if _known(gap) else None,
            "have": _dig(d, "test", "sessions"), "need": None, "unit": "συνεδρίες"}


def _stop(d: dict) -> dict:
    gap = _dig(d, "judged", "class_minus_live_pct")
    return {"now": f"Το πιο φαρδύ stop έναντι του σημερινού: {points(gap)} μονάδες ανά θέση." if _known(gap) else None,
            "have": d.get("mature"), "need": d.get("judge_at"), "unit": "θέσεις"}


def _reentry(d: dict) -> dict:
    row = d.get("judged") or _dig(d, "summary", str(d.get("registered"))) or {}
    mean = row.get("mean_excess_pct")
    return {"now": f"Οι επαναγορές πήγαν {points(mean)} μονάδες έναντι της αγοράς." if _known(mean) else None,
            "have": row.get("known"), "need": d.get("judge_at"), "unit": "περιπτώσεις"}


def _profit_lock(d: dict) -> dict:
    arm = _dig(d, "arms", str(d.get("registered"))) or {}
    gap = _dig(arm, "running_now", "mean_pct")
    return {"now": f"Σε {_dig(arm, 'running_now', 'n')} θέσεις που τρέχουν ακόμα, η έξοδος είναι ως τώρα {points(gap)} "
                   "μονάδες έναντι του να τις κρατάμε." if _known(gap) else None,
            "have": _dig(arm, "all_mature", "n"), "need": d.get("judge_at"), "unit": "θέσεις που ωρίμασαν"}


def _pair(first: str, second: str, text: str) -> Callable[[dict], dict]:
    def read(d: dict) -> dict:
        a, b = d.get(first), d.get(second)
        return {"now": text.format(points(a), points(b)) if _known(a, b) else None,
                "have": d.get("sessions"), "need": d.get("judge_at"), "unit": "συνεδρίες"}
    return read


def _candidate_gate(d: dict) -> dict:
    gap = _dig(d, "since_start", "difference_mean")
    return {"now": f"Όσες θα έμεναν έναντι όσων θα έφευγαν: {points(gap)} μονάδες." if _known(gap) else None,
            "have": d.get("sessions"), "need": d.get("judge_at"), "unit": "συνεδρίες"}


def _limits(d: dict) -> dict:
    names = {"exposure": "συνολική έκθεση", "direction": "ίδια κατεύθυνση", "sector": "ίδιος κλάδος"}
    limits = d.get("limits") or {}
    said = [f"{names[k]} {points(_dig(limits, k, 'mean'))}" for k in names if _known(_dig(limits, k, "mean"))]
    counts = [s for k in names if _known(s := _dig(limits, k, "sessions"))]
    return {"now": f"Όσες εγκρίσεις θα έμεναν έναντι όσων θα κόβονταν, σε μονάδες: {', '.join(said)}." if said else None,
            "have": max(counts) if counts else None, "need": d.get("judge_at"), "unit": "συνεδρίες"}


def _trader_v2(d: dict) -> dict:
    gap = _dig(d, "sides", "short", "mean")
    return {"now": f"Τα short σε αδύναμες εταιρείες έναντι των άλλων short: {points(gap)} μονάδες." if _known(gap) else None,
            "have": _dig(d, "sides", "short", "sessions"), "need": d.get("judge_at"), "unit": "συνεδρίες"}


def _overextension(d: dict) -> dict:
    # its rules show no result before the one final reading (RULES_REVIEW section 46)
    return {"now": None, "have": _dig(d, "counts", "sessions"), "need": _dig(d, "rules", "sessions"), "unit": "συνεδρίες"}


def _filter(d: dict) -> dict:
    row = _dig(d, "judged", "excess") or {}
    gap = row.get("mean_difference")
    return {"now": f"Τα short που έκοψε το φίλτρο έναντι όσων πέρασαν: {points(gap)} μονάδες." if _known(gap) else None,
            "have": row.get("sessions"), "need": _dig(d, "test", "min_sessions"), "unit": "συνεδρίες"}


def _setup_gone(d: dict) -> dict:
    row = _dig(d, "judged", "excess") or {}
    gap = row.get("mean_difference")
    return {"now": f"Αν δεν κλείναμε για αυτόν τον λόγο: {points(gap)} μονάδες ανά θέση." if _known(gap) else None,
            "have": row.get("sessions"), "need": _dig(d, "test", "min_sessions"), "unit": "συνεδρίες"}


def _finra(d: dict) -> dict:
    months = d.get("companies") or {}
    last = max(months, default=None)
    return {"now": f"Η λίστα του {last[5:]}/{last[:4]} έχει {months[last]} εταιρείες." if last else None,
            "have": len(months) if months else None, "need": None, "unit": "μήνας με παγωμένη λίστα" if len(months) == 1 else "μήνες με παγωμένη λίστα"}


# id: (agent, name, the question, reader)
EXPERIMENTS: dict[str, tuple[str, str, str, Callable[[dict], dict]]] = {
    "debate_shadow_s12": ("Koulis", "Συζήτηση για κάθε ιδέα",
                          "Ένα τοπικό μοντέλο γράφει γνώμη υπέρ ή κατά για κάθε ιδέα. Ξεχωρίζει τις καλές από τις κακές;", _debate),
    "flip_shadow_s8": ("Yankos, Periklis", "Αντίθετη θέση μετά από αλλαγή κατεύθυνσης",
                       "Όταν κλείνουμε μια θέση επειδή η μετοχή άλλαξε κατεύθυνση, να ανοίγουμε την αντίθετη;", _flip),
    "news_shadow": ("Yankos, Periklis", "Ειδήσεις πριν το άνοιγμα",
                    "Πάνε διαφορετικά οι μετοχές που έχουν σημαντική είδηση;", _news),
    "T3_volume_basis": ("Miltos", "Με τι συγκρίνει τον όγκο ο Miltos",
                        "Να συγκρίνει τον όγκο με την ίδια ώρα των προηγούμενων ημερών;", _volume),
    "F4_held_positions": ("Yankos, Periklis", "Πιο φαρδύ stop στις θέσεις που κρατάμε",
                          "Να έχει η θέση από την πρώτη μέρα όλο το περιθώριο της διάρκειάς της;", _stop),
    "reentry_after_stop": ("Yankos, Periklis", "Επαναγορά μετά το stop",
                           "Όταν μια θέση κλείσει στο stop και η τιμή γυρίσει, να την ξαναγοράζουμε;", _reentry),
    "profit_lock_flip": ("Yankos, Periklis", "Κλείδωμα κέρδους στις θέσεις τριμήνου",
                         "Σε θέση με κέρδος, να βγαίνουμε μόλις η μετοχή αλλάξει κατεύθυνση;", _profit_lock),
    "giannis_v2_shadow": ("Giannis", "Νέος βαθμός του Giannis (v2)",
                          "Ένας βαθμός μόνο από όσα έχουν αποδειχθεί ξεχωρίζει καλύτερα τις εταιρείες;",
                          _pair("v2_spread_mean", "live_spread_mean",
                                "Οι καλύτερες μείον οι χειρότερες εταιρείες: ο νέος βαθμός {}, ο σημερινός {} μονάδες.")),
    "petros_gate_v2_shadow": ("Petros", "Η πύλη του Petros με τον νέο βαθμό",
                              "Να περνά ο Petros τις εταιρείες με τον νέο βαθμό του Giannis;",
                              _pair("v2_pass_mean", "live_pass_mean",
                                    "Όσες θα περνούσε {}, όσες περνά σήμερα {} μονάδες έναντι της αγοράς.")),
    "petros_gate_candidate_shadow": ("Petros", "Πιο αυστηρή πύλη του Petros",
                                     "Να περνούν μόνο οι καθαροί υποψήφιοι και όχι όσοι θέλουν χειροκίνητο έλεγχο;", _candidate_gate),
    "giannis_no_net_cash_shadow": ("Giannis", "Βαθμός χωρίς τους πόντους για μετρητά",
                                   "Ο Giannis ξεχωρίζει καλύτερα αν δεν δίνει πόντους για καθαρά μετρητά;",
                                   _pair("alt_spread_mean", "ref_spread_mean",
                                         "Οι καλύτερες μείον οι χειρότερες εταιρείες: χωρίς τους πόντους {}, με αυτούς {} μονάδες.")),
    "sector_kpis_v2_shadow": ("Giannis, τομείς", "Δύο δείκτες των τομέων στον νέο βαθμό",
                              "Βοηθούν δύο δείκτες ανά κλάδο τον νέο βαθμό του Giannis;",
                              _pair("alt_spread_mean", "ref_spread_mean",
                                    "Οι καλύτερες μείον οι χειρότερες εταιρείες: με τους δείκτες {}, χωρίς αυτούς {} μονάδες.")),
    "koulis_limits_shadow": ("Koulis", "Όρια στο χαρτοφυλάκιο",
                             "Να κόβει ο Koulis όταν μαζεύονται πολλές θέσεις στην ίδια πλευρά ή στον ίδιο κλάδο;", _limits),
    "trader_v2_shadow": ("Yankos, Periklis", "Short μόνο σε αδύναμες εταιρείες",
                         "Πάνε καλύτερα τα short όταν η εταιρεία έχει χαμηλό νέο βαθμό;", _trader_v2),
    "overextension_return_test": ("Yankos", "Επιστροφή του mean_reversion_overextension short",
                                  "Αξίζει να ξαναστείλει εντολές αυτή η στρατηγική;", _overextension),
    "setup_gone_no_extension": ("Yankos, Periklis", "Έξοδος επειδή η μετοχή «τέντωσε»",
                                "Κλείνουμε πολύ νωρίς θέσεις που απλώς ανέβηκαν;", _setup_gone),
    "fundamental_filter_shorts": ("Yankos, Periklis", "Το φίλτρο ποιότητας στα short",
                                  "Κόβει το φίλτρο short που θα πήγαιναν καλύτερα;", _filter),
    "finra_confirm_freeze": ("Έρευνα", "Θέσεις short από τη FINRA",
                             "Προβλέπουν κάτι τα στοιχεία της FINRA; Η κρίση θα γίνει μία φορά, μετά τον Ιούλιο του 2028.", _finra),
    "insider_confirm_freeze": ("Έρευνα", "Αγορές στελεχών σε πολύ μικρές εταιρείες",
                               "Πάνε καλύτερα οι μικρές εταιρείες που αγοράζει στέλεχός τους; Η κρίση θα γίνει μία φορά, τον Μάρτιο του 2029.", _finra),
}


def _outcome(verdict: Any) -> str:
    if verdict in COLLECTING:
        return "collecting"
    if verdict in BETTER:
        return "better"
    if verdict in NO_GAIN or verdict == "failed":
        return "no_gain"
    if verdict == "deadline_insufficient":
        return "no_sample"
    return "unknown"


def _deadline(payload: dict[str, Any]) -> str | None:
    """The last day of a measurement, when its file names one."""
    value = payload.get("deadline") or _dig(payload, "measure", "judge_date") or _dig(payload, "registered", "judge_date")
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        return None


def experiments(root: Path) -> list[dict[str, Any]]:
    registry = _read(root / "jarvis_checks.json") or {}
    out = []
    for check in registry.get("checks") or []:
        cid, output = str(check.get("id")), check.get("output")
        if not output or cid in NOT_EXPERIMENTS or (check.get("report_only") and cid not in EXPERIMENTS):
            continue  # a reminder without a measurement, or a file that is only refreshed
        agent, name, question, reader = EXPERIMENTS.get(cid, ("", str(check.get("title") or cid), "", None))
        row = {"id": cid, "agent": agent, "name": name, "question": question, "outcome": "unknown", "now": None,
               "have": None, "need": None, "unit": None, "deadline": None, "file": str(output), "readable": False}
        payload = _read(root / str(output))
        if payload is not None:
            row["readable"] = True
            row["deadline"] = _deadline(payload)
            row["outcome"] = ("collecting" if check.get("report_only")
                              else _outcome(_dig(payload, *str(check.get("verdict_path") or "verdict").split("."))))
            if reader:
                row.update(reader(payload))
        out.append(row)
    return out + _period(root)


def _period(root: Path) -> list[dict[str, Any]]:
    payload = _read(root / PERIOD) or {}
    return [{"id": f"{_dig(payload, 'period', 'id')}:{x.get('id')}", "agent": "Διδάγματα", "name": str(x.get("title") or x.get("id")),
             "question": f"Πείραμα {x.get('id')} της περιόδου {_dig(payload, 'period', 'id') or ''}".strip() + ".",
             "outcome": _outcome(x.get("verdict")),
             "now": (f"Διαφορά ανά μέρα: {points(x.get('mean_daily_difference_pct'))} μονάδες"
                     + {"worse": ". Αρνητική σημαίνει ότι το δίδαγμα είχε δίκιο.",
                        "better": ". Θετική σημαίνει ότι το δίδαγμα είχε δίκιο."}.get(str(x.get("lean")), ".")
                     if _known(x.get("mean_daily_difference_pct")) else None),
             "have": x.get("sessions"), "need": payload.get("min_sessions"), "unit": "συνεδρίες",
             "deadline": x.get("judge_date"), "file": str(PERIOD), "readable": True}
            for x in payload.get("experiments") or [] if isinstance(x, dict)]


def strategies(root: Path, evaluation: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    """The strategies that send no order, with what their ideas did over a five-session hold. None: not readable."""
    config = _read(root / "scanner_config.json")
    if config is None:
        return None
    measured = _dig(evaluation, "holding_shadow", "strategies") or {}
    out = []
    for item in _dig(config, "paper_session", "shadow_only_strategies") or []:
        playbook, _, direction = str(item).partition(":")
        found = [(key.split(" · ")[0], rows) for key, rows in measured.items()
                 if key.split(" · ")[1:] == [playbook, direction]]
        for agent, rows in found or [(None, {})]:
            cell = rows.get("week · fixed") or {}
            out.append({"agent": agent, "playbook": playbook, "direction": direction, "known": cell.get("known"),
                        "days": cell.get("days"), "mean_excess_pct": cell.get("mean_excess_pct"),
                        "beat_spy_pct": cell.get("beat_spy_pct"),
                        "enough": cell.get("status") == "judged" if cell else None})
    return sorted(out, key=lambda r: (r["agent"] or "~", r["playbook"], r["direction"]))


def lessons(evaluation: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    """How many lessons each agent has in shadow, per state. None: the evaluation cannot be read."""
    if evaluation is None or not isinstance(evaluation.get("shadow_follow"), list):
        return None
    counted: dict[str, Counter] = {}
    for lesson in evaluation["shadow_follow"]:
        counted.setdefault(str(lesson.get("target_agent")), Counter())[str(lesson.get("verdict"))] += 1
    return [{"agent": agent, "total": sum(c.values()), "confirmed": c["confirmed"], "same_direction": c["same_direction"],
             "not_confirmed": c["not_confirmed"],
             "collecting": sum(c.values()) - c["confirmed"] - c["same_direction"] - c["not_confirmed"]}
            for agent, c in sorted(counted.items(), key=lambda kv: -sum(kv[1].values()))]


def read(root: Path, answers: dict[str, str] | None = None) -> dict[str, Any]:
    """``answers``: the state of Jarvis's proposal per check id or period experiment (``P1:E5``): open, later, ..."""
    evaluation = _read(root / EVALUATION)
    rows = experiments(root)
    for row in rows:
        row["answer"] = (answers or {}).get(row["id"])
    return {"experiments": rows, "strategies": strategies(root, evaluation), "lessons": lessons(evaluation),
            "evaluated_at": (evaluation or {}).get("generated_at")}
