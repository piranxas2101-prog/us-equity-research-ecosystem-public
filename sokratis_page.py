"""Sokratis's report as one short page in Greek (owner 2026-12-28: «Ναι, ετοίμασέ τη»): at most five lessons per
trader - what, on how much sample, which way, how sure - and "the measures disagree" where they do.

The report had grown to 180 KB of mixed Greek and English, and it called a lesson "confirmed" while another measure
pointed the other way. The long lists stay, in ``<prefix>_details_latest.md``.

Which lessons are shown, in this order:
1. proven for the trader (``trader_advice``'s monthly judgement);
2. confirmed in shadow (``paper_learning``), checked against the second measure below;
3. the nearest to a judgement: ``avoid`` / ``prefer`` lessons with at least ``MIN_WINDOWS`` independent windows whose
   mean reaches the test's own margin in the lesson's direction, against SPY and beta-adjusted. They are picked
   because they look good so far, so the page says they are no proof.

The second measure is that of ``trader_advice.track_record``: every candidate of the trader after the lesson was made, a
5-session hold, each ticker once per window. A final verdict of a measurement period counts as well.

Written for reading only: no trader, gate or order reads it, and it judges nothing. What is not known is said so.
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import statistics
from typing import Any

import sokratis_suggestions as ss
import trader_advice

TRADERS = ss.TRADERS
MAX_LESSONS = 5
MIN_WINDOWS = 5  # half of what the traders' test asks: below it a lesson is not worth a line yet
# RULES_REVIEW sections 46 and 47: the five-year lab counts shorts on stocks that cannot really be borrowed
SHORTS_NOTE = ("Δεν γράφω ποια short «δουλεύουν» σε τέτοια αγορά: η πενταετία τα δείχνει κερδοφόρα, αλλά στις μετοχές που μπορούμε "
               "πράγματι να σορτάρουμε κανένα δεν βγήκε αποδεδειγμένα κερδοφόρο μετά τα έξοδα (έρευνα 23/12/2026).")
STATE_GR = {"proven": "αποδεδειγμένο για τον ίδιο", "confirmed": "επιβεβαιώθηκε και στις δύο μετρήσεις",
            "confirmed_alone": "επιβεβαιώθηκε στο shadow · δεύτερη μέτρηση: άγνωστη",
            "disagree": "οι μετρήσεις διαφωνούν, μην το ακολουθήσεις ακόμα", "collecting": "μαζεύει δείγμα, δεν είναι απόδειξη"}
PERIOD_GR = {"passed": "πέρασε", "failed": "απέτυχε", "insufficient_sample": "δεν έφτασε το δείγμα"}
# field: ("όταν ..." with {v}, {value: word}); a field or value not here is written as it is stored
RANGE = {"<-10%": "κάτω από -10%", "0..10%": "0 έως 10%", "10..25%": "10 έως 25%", ">=25%": "25% και πάνω"}
TREND = {"improving": "βελτιώνεται", "worsening": "χειροτερεύει", "steady": "είναι σταθερό"}
FIFTH = {"top 20%": "στο ανώτερο 20%", "middle 60%": "στο μεσαίο 60%", "bottom 20%": "στο κατώτερο 20%"}
WORDS: dict[str, tuple[str, dict[str, str]]] = {
    "volatility": ("η μεταβλητότητα είναι {v}", {"calm": "χαμηλή", "normal": "κανονική", "high": "υψηλή",
                                                   "very_high": "πολύ υψηλή"}),
    "vol_126d": ("η μεταβλητότητα εξαμήνου είναι {v}", {"50pct_plus": "50% και πάνω"}),
    "results_growth_bucket": ("η ανάπτυξη εσόδων είναι {v}", RANGE),
    "pr_revenue_growth": ("η ανάπτυξη εσόδων στο δελτίο είναι {v}", RANGE),
    "results_revenue_trend": ("ο ρυθμός των εσόδων {v}", {"accelerating": "επιταχύνει", "decelerating": "επιβραδύνει",
                                                            "steady": "είναι σταθερός"}),
    "results_gross_margin": ("το μικτό περιθώριο {v}", TREND),
    "results_operating_margin": ("το λειτουργικό περιθώριο {v}", TREND),
    "results_dilution": ("η εταιρεία {v}", {"True": "εκδίδει πολλές νέες μετοχές", "False": "δεν εκδίδει πολλές νέες μετοχές"}),
    "results_losses": ("οι ζημιές {v}", {"widening": "μεγαλώνουν", "narrowing": "μικραίνουν"}),
    "results_runway": ("τα μετρητά φτάνουν για {v}", {"<12m": "λιγότερο από 12 μήνες", "12-24m": "12 έως 24 μήνες",
                                                         ">=24m": "24 μήνες και πάνω"}),
    "results_this_week": ("{v}", {"yes": "βγήκαν αποτελέσματα μέσα στην εβδομάδα",
                                   "no": "δεν βγήκαν αποτελέσματα μέσα στην εβδομάδα"}),
    "market_cap": ("η εταιρεία είναι {v}", {"micro": "πολύ μικρή", "small": "μικρή", "mid": "μεσαία", "large": "μεγάλη",
                                              "mega": "κολοσσός"}),
    "market_mood": ("η διάθεση της αγοράς είναι {v}", {"anxious": "ανήσυχη", "calm": "ήρεμη"}),
    "market_appetite": ("η αγορά {v}", {"on": "θέλει ρίσκο", "neutral": "είναι ουδέτερη στο ρίσκο", "off": "φοβάται το ρίσκο"}),
    "market_rewards": ("η αγορά ανταμείβει {v}", {"longs": "τα long", "shorts": "τα short", "both": "και τα long και τα short"}),
    "premarket_gap": ("το κενό πριν το άνοιγμα είναι {v}", {"with": "υπέρ της θέσης", "against": "εναντίον της θέσης",
                                                               "against_large": "πολύ εναντίον της θέσης", "flat": "μικρό"}),
    "returned_after_demotion": ("{v}", {"no": "η ιδέα δεν είχε υποβιβαστεί πριν", "after_gap": "η ιδέα επέστρεψε μετά από κενό",
                                         "after_filing": "η ιδέα επέστρεψε μετά από ανακοίνωση στην SEC"}),
    "long_quality": ("η ποιότητα της εταιρείας είναι {v}", FIFTH),
    "avoid": ("το σκορ προειδοποίησης της εταιρείας είναι {v}", FIFTH),
    "piotroski": ("το σκορ Piotroski είναι {v}", {"strong": "δυνατό", "middle": "μεσαίο", "weak": "αδύναμο"}),
    "fundamental_filter": ("το θεμελιώδες φίλτρο {v}", {"pass": "την αφήνει να περάσει", "blocked": "την κόβει"}),
    "giannis_v2": ("το σκορ Giannis v2 είναι {v}", {"60_plus": "60 και πάνω"}),
    "sector": ("ο κλάδος είναι {v}", {}),
    "weekday": ("η μέρα είναι {v}", {"Mon": "Δευτέρα", "Tue": "Τρίτη", "Wed": "Τετάρτη", "Thu": "Πέμπτη", "Fri": "Παρασκευή"}),
    "standing": ("η θέση της στη σειρά της στρατηγικής είναι {v}", {"rest": "έξω από το πρώτο 25%", "top_25pct": "στο πρώτο 25%",
                                                                       "top_10pct": "στο πρώτο 10%"}),
    "score": ("το σκορ σήματος είναι {v}", {}),
    "catalyst": ("ο λόγος κίνησης είναι {v}", {"earnings_guidance": "αποτελέσματα ή πρόβλεψη εταιρείας",
                                                "listing_compliance": "θέμα συμμόρφωσης στο χρηματιστήριο",
                                                "dilution_capital_structure": "έκδοση νέων μετοχών",
                                                "technical_market_structure": "τεχνική κίνηση"}),
}


# ------------------------------------------------------------------------------------------------------ inputs

def measure(root: Path, wanted: set[str] = frozenset()) -> dict[str, Any] | None:
    """The open ``avoid`` / ``prefer`` suggestions, and those ``wanted`` by id whatever they say, measured on each
    trader's own candidates up to now (read-only, nothing is judged or stored); None when the lessons or the measured
    ideas cannot be read. The numbers are ``trader_advice.track_record``'s, without its test."""
    suggestions, _ = ss.load_suggestions(root / "data" / "market_intel.db")
    ideas = ss.load_ideas(root / "data" / "paper_learning.db", root) if suggestions else []
    if not ideas:
        return None
    swing, windows = ss.swing_longs(root), trader_advice.windows_of(ideas)
    records: dict[str, dict[str, Any]] = {}
    for trader in TRADERS:
        mine = [i for i in ideas if i.get("agent") == trader]
        records[trader] = {}
        for s in suggestions:
            if s["scope"].get("agent", trader) != trader or s["action"] not in trader_advice.LEAN or (
                    s["action"] not in trader_advice.FOLLOWABLE and s["lesson_id"] not in wanted):
                continue
            row: dict[str, Any] = {}
            for prefix, field in (("", "excess_pct"), ("beta_", "beta_excess_pct")):
                values, _ = trader_advice.window_effects(trader, s, mine, swing, field=field, windows=windows)
                row[f"{prefix}windows"] = len(values)
                row[f"{prefix}mean_pct"] = round(statistics.fmean(values), 3) if values else None
            records[trader][s["lesson_id"]] = row
    return {"suggestions": suggestions, "swing": swing, "records": records}


def period_verdicts(root: Path) -> dict[str, list[dict[str, str]]]:
    """{lesson_id: [{period, verdict}]} of the measurement periods' final verdicts (a running test says nothing)."""
    out: dict[str, list[dict[str, str]]] = {}
    for path in sorted((root / "output" / "paper_learning").glob("period_experiments*_latest.json")):
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for exp in result.get("experiments") or []:
            if exp.get("final") and exp.get("verdict") in PERIOD_GR:
                for lesson_id in exp.get("lesson_ids") or []:
                    out.setdefault(str(lesson_id), []).append(
                        {"period": str((result.get("period") or {}).get("id") or "?"), "verdict": exp["verdict"]})
    return out


def strategies_without_orders(root: Path) -> set[str] | None:
    """The "playbook:direction" pairs that send no order; None when the settings cannot be read."""
    try:
        config = json.loads((root / "scanner_config.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return {str(s) for s in (config.get("paper_session") or {}).get("shadow_only_strategies") or []}


# ------------------------------------------------------------------------------------------------------ words

def _condition(field: str, value: str) -> str:
    words = WORDS.get(field)
    return f"{field} = {value}" if words is None else words[0].format(v=words[1].get(value, value))


def say(suggestion: dict[str, Any]) -> str:
    """The lesson as one Greek sentence."""
    scope = suggestion["scope"]
    where = " ".join(str(v) for v in (scope.get("playbook") or "όλες οι ιδέες", scope.get("direction")) if v)
    text = f"{where}: {ss.action_label(suggestion)}"
    if suggestion["condition"]:
        text += " όταν " + " και ".join(_condition(k, str(v)) for k, v in suggestion["condition"].items())
    return text


def _number(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def _gap(value: float) -> str:
    return f"{_number(abs(value))} μονάδες {'χειρότερα' if value < 0 else 'καλύτερα'}"


COMPARED = {"avoid": "όσες υποψήφιες το έχουν πήγαν {gap} από τις άλλες", "prefer": "όσες υποψήφιες το έχουν πήγαν {gap} από τις άλλες",
            "one_slot": "οι ιδέες μετά την πιο δυνατή πήγαν {gap} από αυτήν",
            "hold_week": "αυτή η κράτηση πήγε {gap} από εκείνη που αντικαθιστά",
            "close_same_day": "το κλείσιμο την ίδια μέρα πήγε {gap} από την εβδομάδα"}


def _numbers(row: dict[str, Any]) -> str:
    if row.get("mean_pct") is None:
        return "άγνωστο ακόμα στις υποψήφιές του"
    text = COMPARED[row["action"]].format(gap=_gap(row["mean_pct"]))
    if row.get("results_only"):
        text += " που έβγαλαν αποτελέσματα την ίδια εβδομάδα"
    if row["action"] in ("avoid", "prefer", "one_slot"):
        text += " σε κράτηση 5 συνεδριών"
    text += (" (χωρίς την κίνηση της αγοράς: "
             + ("άγνωστο" if row.get("beta_mean_pct") is None else _gap(row["beta_mean_pct"])) + ")")
    return text + f". Δείγμα: {row['windows']} πενθήμερα, χρειάζονται {trader_advice.TEST['min_windows']}"


# ------------------------------------------------------------------------------------------------------ build

def _leans(row: dict[str, Any], margin: float = 0.0) -> bool | None:
    """Whether both yardsticks go the lesson's way by at least ``margin``; one known against is False, else one
    unknown is None."""
    lean = trader_advice.LEAN[row["action"]]
    signed = [None if row.get(k) is None else row[k] * lean for k in ("mean_pct", "beta_mean_pct")]
    if any(v is not None and (v <= 0 or v < margin) for v in signed):
        return False
    return None if None in signed else True


def _state(kind: str, row: dict[str, Any]) -> str:
    """What the page may call the lesson: proven or confirmed only while no other measure says the opposite."""
    if any(p["verdict"] == "failed" for p in row["periods"]):
        return "disagree"
    if kind == "collecting":
        return kind
    agrees = _leans(row) if row.get("action") in trader_advice.LEAN else None
    if agrees is False:
        return "disagree"
    if kind == "proven":
        return "proven"
    return "confirmed" if agrees else "confirmed_alone"


def _row(kind: str, lesson_id: str, text: str | None, suggestion: dict[str, Any] | None, record: dict[str, Any] | None,
         periods: dict[str, Any], no_orders: set[str] | None) -> dict[str, Any]:
    record = record or {}
    row: dict[str, Any] = {"lesson_id": lesson_id, "text": say(suggestion) if suggestion else text or lesson_id,
                           "action": suggestion["action"] if suggestion else None,
                           **{k: record.get(k) for k in ("windows", "mean_pct", "beta_mean_pct")},
                           "periods": periods.get(lesson_id) or [], "sends_orders": None}
    condition = (suggestion or {}).get("condition") or {}
    row["results_only"] = (row["action"] in trader_advice.FOLLOWABLE and "results_this_week" in condition
                           and len(condition) > 1)  # as ``ss.comparable``
    scope = (suggestion or {}).get("scope") or {}
    if no_orders is not None and scope.get("playbook") and scope.get("direction"):
        row["sends_orders"] = f"{scope['playbook']}:{scope['direction']}" not in no_orders
    row["state"] = _state(kind, row)
    return row


def _lessons(trader: str, view: dict[str, Any], measured: dict[str, Any] | None, periods: dict[str, Any],
             no_orders: set[str] | None) -> list[dict[str, Any]]:
    suggestions = {s["lesson_id"]: s for s in (measured or {}).get("suggestions") or []}
    records = ((measured or {}).get("records") or {}).get(trader) or {}
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_texts: set[str] = set()

    def add(row: dict[str, Any]) -> None:
        if row["lesson_id"] not in seen_ids and row["text"] not in seen_texts:
            rows.append(row)
        seen_ids.add(row["lesson_id"])
        seen_texts.add(row["text"])

    for kind, items in (("proven", view.get("proven_for_him") or []), ("confirmed", view.get("confirmed_in_shadow") or [])):
        for item in items:
            lesson_id = str(item.get("lesson_id"))
            add(_row(kind, lesson_id, item.get("text"), suggestions.get(lesson_id), records.get(lesson_id), periods,
                     no_orders))
    margin = trader_advice.TEST["margin_pct"]
    nearest = []
    for lesson_id, suggestion in suggestions.items():
        record = records.get(lesson_id)
        if record is None or suggestion["action"] not in trader_advice.FOLLOWABLE or record["windows"] < MIN_WINDOWS:
            continue
        row = _row("collecting", lesson_id, None, suggestion, record, periods, no_orders)
        if _leans(row, margin) and row["state"] == "collecting":
            nearest.append(row)
    # strategies that send orders first, then the largest sample, then the smaller of the two effects
    nearest.sort(key=lambda r: (r["sends_orders"] is False, -r["windows"],
                                -min(abs(r["mean_pct"]), abs(r["beta_mean_pct"])), r["lesson_id"]))
    for row in nearest:
        add(row)
    return rows[:MAX_LESSONS]


def build(key_lessons: dict[str, Any], measured: dict[str, Any] | None, *, periods: dict[str, Any],
          no_orders: set[str] | None) -> dict[str, Any]:
    """The page's content from the teacher's key lessons, the second measure and the periods' verdicts."""
    traders = {}
    for trader, view in (key_lessons.get("traders") or {}).items():
        proven = view.get("proven_for_him")
        longs = [{**m, "sends_orders": None if no_orders is None else
                  str(m["strategy_side"]).replace(" ", ":") not in no_orders}
                 for m in view.get("market_state") or [] if str(m.get("strategy_side")).endswith(" long")]
        traders[trader] = {
            "proven": None if proven is None else len(proven),
            "lessons": _lessons(trader, view, measured, periods, no_orders),
            "market": {verdict: [m for m in longs if m.get("verdict") == verdict]
                       for verdict in ("works_in_state", "weak_in_state")}}
    return {"schema": "ecosystem.sokratis_page.v1", "market_state": key_lessons.get("market_state"),
            "measured": measured is not None, "traders": traders,
            "authority": "advisory_only: written for reading; no trader, gate or order reads it"}


# ------------------------------------------------------------------------------------------------------ render

def _market_line(market: dict[str, list[dict[str, Any]]]) -> str:
    def names(items: list[dict[str, Any]]) -> str:
        return ", ".join(f"{m['strategy_side']} ({m['edge_vs_random_pct_points']:+.1f} μονάδες σε {m['horizon_days']} "
                         f"συνεδρίες{', χωρίς εντολές τώρα' if m['sends_orders'] is False else ''})".replace(".", ",")
                         for m in items) or "κανένα"
    return (f"Σε τέτοια αγορά, στην πενταετία και έναντι τυχαίας εισόδου: πάνε καλύτερα {names(market['works_in_state'])}"
            f" · πάνε χειρότερα {names(market['weak_in_state'])}.")


def render(result: dict[str, Any], details: str | None = None, generated_at: str | None = None) -> str:
    from macro_environment import MARKET_STATE_GR

    state = result.get("market_state")
    when = ""
    if generated_at:
        when = f" · {datetime.fromisoformat(generated_at):%d/%m/%Y}"
    lines = [f"# Τι διδάσκει ο Sokratis{when}", "",
             f"Έως {MAX_LESSONS} διδάγματα για κάθε trader. Μόνο για διάβασμα: δεν αλλάζουν καμία εντολή.", "",
             f"Αγορά: {MARKET_STATE_GR.get(state, state) if state else 'άγνωστη'}. {SHORTS_NOTE}", ""]
    if not result.get("measured"):
        lines += ["Προσοχή: η μέτρηση δεν διαβάστηκε απόψε, οπότε δείγμα και κατεύθυνση είναι άγνωστα.", ""]
    for trader, view in result["traders"].items():
        proven = view["proven"]
        lines += [f"## {trader.capitalize()}", "",
                  "Αποδεδειγμένα για τον ίδιο: "
                  + ("άγνωστο" if proven is None else "κανένα ακόμα" if proven == 0 else str(proven)) + ".", ""]
        for n, row in enumerate(view["lessons"], 1):
            lines.append(f"{n}. **{row['text']}**")
            lines.append(f"   - Πόσο σίγουρο: {STATE_GR[row['state']]}.")
            if row["action"] is not None:
                lines.append(f"   - Τι δείχνει: {_numbers(row)}.")
            for period in row["periods"]:
                lines.append(f"   - Τεστ περιόδου {period['period']}: {PERIOD_GR[period['verdict']]}.")
            if row["sends_orders"] is False:
                lines.append("   - Η στρατηγική δεν στέλνει εντολές τώρα, μόνο μετριέται.")
        if not view["lessons"]:
            lines.append("Κανένα δίδαγμα δεν ξεχωρίζει ακόμα." if result.get("measured") else
                         "Άγνωστο ποια διδάγματα ξεχωρίζουν.")
        lines += ["", _market_line(view["market"]), ""]
    if details:
        lines += [f"Όλα τα διδάγματα και οι πίνακες: {details}", ""]
    return "\n".join(lines)
