"""Giannis's weekend review: he reads his own record and his shadows and writes what he learned. Nothing changes.

Owner 2026-12-04: «αυτά τα shadow θα πρέπει κάπως να τα παίρνει και ο agent όταν αποδεικνύονται· επίσης κάθε τέλος της
εβδομάδας να τα κοιτάει και να μαθαίνει από αυτά, ώστε να ξεκινήσουμε την κριτική του ικανότητα» (RULES_REVIEW
section 18). Every weekend (Jarvis check ``giannis_weekly_review``, Saturday's nightly) Giannis writes
``output/giannis/weekly_review_<date>.md``:

* **his own tiers** - from ``output/outcome_evaluation_latest.json``: per horizon (5, 10, 20 sessions) the median excess
  over SPY of each tier, the best minus the worst, whether his top tier (Core) did worst of all and for how many
  weekends in a row (from his earlier reviews);
* **his shadows** - every shadow label recorded next to his score (Piotroski, Altman, Beneish, long_quality, avoid,
  opportunistic insiders, FINRA days to cover, v2): the live ordering per horizon (description: it is looked at every
  week) and the five-year lab verdict where there is one (``fundamental_rules_latest.json``);
* **self-critique** - plain sentences from those numbers, no model;
* **what he would take** - a shadow counts as proven only when its own one-time, pre-registered test has passed (today:
  ``giannis_v2``'s test). An ordering seen in a weekly look is never proof (each look is another chance of luck).

**Rehearsal (as the traders' advice, owner 2026-11-30).** What he would take is written and measured, nothing reads
it: his score, tiers and Petros are unchanged. Taking a proven shadow into the live score is wired with Claude, after
the measurement period P1 (2026-12-18) and with the owner's yes on its bounds; Jarvis raises it (``READY``).
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
HORIZONS = (5, 10, 20)
TIERS = "giannis"
SHADOWS = {"giannis_piotroski": "Piotroski", "giannis_altman": "Altman Z''", "giannis_beneish": "Beneish",
           "giannis_long_quality": "ποιότητα (long_quality)", "giannis_avoid": "«απόφυγε» (avoid)",
           "giannis_insider_opp_buy": "ευκαιριακές αγορές insiders", "giannis_finra_days_to_cover": "days to cover (FINRA)",
           "giannis_v2": "Giannis v2"}
LAB_PIECES = {"giannis_piotroski": ("giannis", "piotroski_share"), "giannis_v2": ("giannis", "giannis_v2"),
              "giannis_long_quality": ("factors", "long_quality"), "giannis_avoid": ("factors", "avoid"),
              "giannis_insider_opp_buy": ("factors", "insider_opp_buyers_90d"),
              "giannis_finra_days_to_cover": ("factors", "days_to_cover")}
READY = "would adopt a proven shadow"
NEW_YORK = ZoneInfo("America/New_York")


def _results(evaluation: dict[str, Any] | None, agent: str) -> dict[int, dict[str, Any]]:
    return {int(r["horizon_days"]): r for r in (evaluation or {}).get("results") or []
            if r.get("agent_id") == agent and r.get("horizon_days") is not None}


def _own(evaluation: dict[str, Any] | None, history: list[dict[str, Any]]) -> dict[str, Any]:
    out = {}
    by_h = _results(evaluation, TIERS)
    for h in HORIZONS:
        r = by_h.get(h) or {}
        order = r.get("label_order") or []
        medians = {label: (r.get("cells") or {}).get(label, {}).get("median_excess_pct") for label in order}
        known = {label: m for label, m in medians.items() if m is not None}
        best, worst = (order[0], order[-1]) if order else (None, None)
        # review 2026-12-04: unknown when the top tier's median is unknown or nothing else is known to compare with -
        # alone it is not "the worst of all", and missing it is not "not the worst"
        top_worst = (None if not order or best not in known or len(known) < 2
                     else known[best] == min(known.values()))
        streak = 0
        if top_worst:
            streak = 1
            for earlier in history:
                if ((earlier.get("own_tiers") or {}).get(str(h)) or {}).get("top_tier_worst_of_all"):
                    streak += 1
                else:
                    break
        out[str(h)] = {"ordering": r.get("ordering"), "medians": medians, "best_label": best, "worst_label": worst,
                       "best_minus_worst": (round(known[best] - known[worst], 3)
                                            if best in known and worst in known else None),
                       "top_tier_worst_of_all": top_worst, "weeks_top_tier_worst": streak}
    return out


def _lab_verdict(lab: dict[str, Any] | None, name: str) -> str | None:
    where = LAB_PIECES.get(name)
    if not lab or not where:
        return None
    section = lab.get(where[0]) or {}
    section = section.get("pieces", section) if where[0] == "giannis" else section
    return (section.get(where[1]) or {}).get("verdict")


def build(evaluation: dict[str, Any] | None, *, v2: dict[str, Any] | None, lab: dict[str, Any] | None,
          history: list[dict[str, Any]], today: date) -> dict[str, Any]:
    own = _own(evaluation, history)
    shadows = []
    for name, title in SHADOWS.items():
        by_h = _results(evaluation, name)
        shadows.append({"name": name, "title": title,
                        "ordering": {str(h): (by_h.get(h) or {}).get("ordering") for h in HORIZONS},
                        "five_year": _lab_verdict(lab, name)})
    v2_state = {"verdict": (v2 or {}).get("verdict"), "sessions": (v2 or {}).get("sessions"),
                "judged": (v2 or {}).get("judged")}
    import giannis_v2

    would_adopt = []
    if v2_state["verdict"] == giannis_v2.PASSED:
        would_adopt.append({"shadow": "giannis_v2", "evidence": v2_state["judged"],
                            "change": "rank by v2 instead of the live score (tiers from v2's rank)",
                            "status": "rehearsal: written, nothing reads it; live only with Claude and the owner's "
                                      "yes after P1"})
    critique = []
    for h in ("20", "10"):
        o = own[h]
        if o["top_tier_worst_of_all"]:
            critique.append(f"Σε {h} συνεδρίες η Core, που τη θεωρώ την καλύτερη κατηγορία μου, πήγε χειρότερα από όλες "
                            f"(διάμεση {o['medians'].get(o['best_label'])}%)· {o['weeks_top_tier_worst']} Σαββατοκύριακα "
                            "στη σειρά. Η κρίση μου στην κορυφή δεν στέκει.")
            break
    if own["20"]["ordering"] == "ordered":
        critique.append("Σε 20 συνεδρίες οι κατηγορίες μου πήγαν με τη σειρά που τις έβαλα.")
    for s in shadows:
        if s["ordering"].get("10") == "ordered" and s["ordering"].get("20") in ("ordered", "insufficient_sample", None):
            critique.append(f"Το shadow «{s['title']}» ταξινομεί σωστά στις 10 συνεδρίες (περιγραφή, όχι απόδειξη).")
        elif s["ordering"].get("10") == "inverted":
            critique.append(f"Το shadow «{s['title']}» πάει ανάποδα στις 10 συνεδρίες.")
    if v2_state["verdict"] in (None, "collecting"):
        critique.append("Το v2 μου μαζεύει ακόμα δείγμα για το τεστ του· δεν το παίρνω πριν αποδειχθεί.")
    return {"schema": "ecosystem.giannis_weekly_review.v1", "date": today.isoformat(), "own_tiers": own,
            "shadows": shadows, "v2": v2_state, "self_critique": critique, "would_adopt": would_adopt,
            "verdict": READY if would_adopt else "learning", "active_decisions_changed": False}


def render(review: dict[str, Any]) -> str:
    def v(x: Any) -> str:
        return "άγνωστο" if x is None else str(x)

    names = {"ordered": "με τη σειρά", "inverted": "ανάποδα", "mixed": "μικτά", "insufficient_sample": "λίγο δείγμα"}
    lines = [f"# Η εβδομαδιαία αυτοκριτική του Giannis ({review['date']})", "",
             "Ο Giannis διαβάζει τα αποτελέσματα της δικής του κατάταξης και των shadow του και γράφει τι μαθαίνει. "
             "Τίποτα δεν αλλάζει στο σκορ, στις κατηγορίες ή στις εντολές.", "", "## Τι κατάλαβα", ""]
    lines += [f"- {line}" for line in review["self_critique"]] or ["- Τίποτα καινούριο αυτή την εβδομάδα."]
    lines += ["", "## Η δική μου κατάταξη (διάμεση υπέρβαση SPY %)", "",
              "| συνεδρίες | σειρά | " + " | ".join(["Core", "Selective", "Speculative", "Avoid"]) +
              " | καλύτερη − χειρότερη | Core χειρότερη (εβδομάδες) |", "|---|---|---|---|---|---|---|---|"]
    for h, o in review["own_tiers"].items():
        medians = list(o["medians"].values()) + [None] * (4 - len(o["medians"]))
        lines.append(f"| {h} | {names.get(o['ordering'], v(o['ordering']))} | " + " | ".join(v(m) for m in medians[:4])
                     + f" | {v(o['best_minus_worst'])} | {v(o['top_tier_worst_of_all'])} ({o['weeks_top_tier_worst']}) |")
    lines += ["", "## Τα shadow μου", "",
              "| shadow | 5 συν. | 10 συν. | 20 συν. | πέντε χρόνια (εργαστήριο) |", "|---|---|---|---|---|"]
    for s in review["shadows"]:
        lines.append(f"| {s['title']} | " + " | ".join(names.get(s["ordering"].get(str(h)), v(s["ordering"].get(str(h))))
                                                       for h in HORIZONS) + f" | {v(s['five_year'])} |")
    v2 = review["v2"]
    lines += ["", f"Giannis v2 (το τεστ του, μία φορά): {v(v2['verdict'])} · συνεδρίες {v(v2['sessions'])}.", "",
              "## Τι θα έπαιρνα (πρόβα: γράφεται, δεν το διαβάζει τίποτα)", ""]
    lines += [f"- {a['shadow']}: {a['change']} · {a['status']}" for a in review["would_adopt"]] or [
        "- Τίποτα: κανένα shadow δεν έχει περάσει ακόμα το δικό του τεστ, ορισμένο από πριν."]
    lines += ["", "Απόδειξη είναι μόνο ένα τεστ ορισμένο από πριν που περνά μία φορά· η σειρά που φαίνεται σε μια "
                  "εβδομαδιαία ματιά είναι περιγραφή. Η υιοθέτηση γίνεται με το Claude και το ναι του ιδιοκτήτη."]
    return "\n".join(lines) + "\n"


def _read(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def run(root: Path, *, today: date | None = None, write: bool = True) -> dict[str, Any]:
    today = today or datetime.now(NEW_YORK).date()
    out = root / "output" / "giannis"
    history_path = out / "weekly_review_history.json"
    history = [h for h in (_read(history_path) or {}).get("weeks", []) if h.get("date") != today.isoformat()]
    history.sort(key=lambda h: h.get("date") or "", reverse=True)
    review = build(_read(root / "output" / "outcome_evaluation_latest.json"),
                   v2=_read(root / "output" / "strategy_lab" / "giannis_v2_latest.json"),
                   lab=_read(root / "output" / "strategy_lab" / "fundamental_rules_latest.json"),
                   history=[h for h in history if (h.get("date") or "") < today.isoformat()], today=today)
    if write:
        out.mkdir(parents=True, exist_ok=True)
        text = json.dumps(review, ensure_ascii=False, indent=2)
        (out / f"weekly_review_{today.isoformat()}.md").write_text(render(review), encoding="utf-8")
        (out / "weekly_review_latest.md").write_text(render(review), encoding="utf-8")
        (out / "weekly_review_latest.json").write_text(text, encoding="utf-8")
        weeks = [{"date": review["date"], "own_tiers": review["own_tiers"], "verdict": review["verdict"]}] + history
        history_path.write_text(json.dumps({"weeks": weeks}, ensure_ascii=False, indent=2), encoding="utf-8")
    return review


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    review = run(args.root)
    print(json.dumps({"date": review["date"], "verdict": review["verdict"],
                      "critique": len(review["self_critique"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
