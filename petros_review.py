"""Petros's weekend review: he reads his verdicts, his gate and his shadows and writes what he learned. Nothing changes.

Owner 2026-12-04 («ναι, φτιάξε και την εβδομαδιαία αυτοκριτική του Petros»; as Giannis's, ``giannis_review.py``;
RULES_REVIEW section 19). Every weekend (Jarvis check ``petros_weekly_review``, Saturday's nightly) Petros writes
``output/petros/weekly_review_<date>.md``:

* **his verdicts** - from ``output/outcome_evaluation_latest.json``: per horizon the median excess over SPY of candidate,
  manual_review, watch and reject;
* **his gate** - candidate and manual_review are the names he lets through to the traders: their median against the
  blocked ones (watch, reject), each weighted by its count; whether the gate passed worse names, and for how many
  weekends in a row (from his earlier reviews; unknown when either side is unknown);
* **his shadows** - the v2 gate's test (``petros_gate_v2``), the fundamental-only model's walk-forward AUC against the
  pre-registered floor (``jarvis_models.MIN_AUC``), and the five-year lab (his gate and his DCF,
  ``fundamental_rules_latest.json``);
* **self-critique** - plain sentences from those numbers, no model;
* **what he would take** - only a shadow whose one-time pre-registered test passed (today: the v2 gate). A rehearsal:
  written, nothing reads it; the readiness gate and the packet are unchanged until the owner decides, with Claude,
  after the measurement period P1 (Jarvis raises it: ``READY``).
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
from pathlib import Path
from typing import Any

import giannis_review

ROOT = Path(__file__).resolve().parent
HORIZONS = (5, 10, 20)
VERDICTS = ("candidate", "manual_review", "watch", "reject")
PASSING = ("candidate", "manual_review")
BLOCKED = ("watch", "reject")
READY = "would adopt a proven shadow"


def _weighted(cells: dict[str, Any], labels: tuple[str, ...]) -> float | None:
    known = []
    for label in labels:
        cell = cells.get(label) or {}
        median, count = cell.get("median_excess_pct"), cell.get("sample_count")
        if median is not None and isinstance(count, int) and count > 0:  # an unknown count leaves the cell out
            known.append((median, count))
    total = sum(n for _, n in known)
    return round(sum(m * n for m, n in known) / total, 3) if total else None


def _own(evaluation: dict[str, Any] | None, history: list[dict[str, Any]]) -> dict[str, Any]:
    out = {}
    by_h = giannis_review._results(evaluation, "petros")
    for h in HORIZONS:
        cells = (by_h.get(h) or {}).get("cells") or {}
        passing, blocked = _weighted(cells, PASSING), _weighted(cells, BLOCKED)
        worse = None if passing is None or blocked is None else passing < blocked
        streak = 0
        if worse:
            streak = 1
            for earlier in history:
                if ((earlier.get("own") or {}).get(str(h)) or {}).get("gate_passed_worse"):
                    streak += 1
                else:
                    break
        out[str(h)] = {"ordering": (by_h.get(h) or {}).get("ordering"),
                       "medians": {v: (cells.get(v) or {}).get("median_excess_pct") for v in VERDICTS},
                       "gate_pass_median": passing, "gate_blocked_median": blocked,
                       "gate_passed_worse": worse, "weeks_gate_worse": streak}
    return out


def build(evaluation: dict[str, Any] | None, *, gate_v2: dict[str, Any] | None, lab: dict[str, Any] | None,
          model: dict[str, Any] | None, history: list[dict[str, Any]], today: date,
          gate_candidate: dict[str, Any] | None = None) -> dict[str, Any]:
    import jarvis_models
    import petros_gate_v2
    import petros_gate_candidate

    own = _own(evaluation, history)
    petros_lab = ((lab or {}).get("giannis") or {}).get("petros") or {}
    auc = ((model or {}).get("metrics") or {}).get("roc_auc")
    shadows = [
        {"name": "gate_v2", "title": "πύλη από το Giannis v2", "verdict": (gate_v2 or {}).get("verdict"),
         "sessions": (gate_v2 or {}).get("sessions"), "v2_pass_mean": (gate_v2 or {}).get("v2_pass_mean"),
         "live_pass_mean": (gate_v2 or {}).get("live_pass_mean")},
        {"name": "model", "title": "μοντέλο θεμελιωδών (shadow)", "roc_auc": auc,
         "floor": jarvis_models.MIN_AUC, "meets_floor": None if auc is None else auc >= jarvis_models.MIN_AUC,
         "trained_at": (model or {}).get("trained_at")},
        {"name": "gate", "title": "η πύλη μου στα πέντε χρόνια",
         "five_year_spread_pct": ((petros_lab.get("gate_pass_vs_blocked") or {}).get("60") or {}).get("spread_pct")},
        {"name": "dcf", "title": "η αποτίμησή μου (DCF) στα πέντε χρόνια",
         "five_year": (petros_lab.get("dcf_upside") or {}).get("verdict")},
        {"name": "gate_candidate", "title": "πύλη μόνο με candidate", "verdict": (gate_candidate or {}).get("verdict"),
         "sessions": (gate_candidate or {}).get("sessions")},
    ]
    would_adopt = []
    if (gate_v2 or {}).get("verdict") == petros_gate_v2.PASSED:
        would_adopt.append({"shadow": "petros_gate_v2", "evidence": (gate_v2 or {}).get("judged"),
                            "change": "let through the v2 gate's names instead of candidate/manual_review",
                            "status": "rehearsal: written, nothing reads it; live only with Claude and the owner's "
                                      "yes after P1"})
    if (gate_candidate or {}).get("verdict") == petros_gate_candidate.PASSED:
        would_adopt.append({"shadow": "petros_gate_candidate", "evidence": (gate_candidate or {}).get("judged"),
                            "change": "let through only the candidate names, not manual_review",
                            "status": "rehearsal: written, nothing reads it; live only with Claude and the owner's "
                                      "yes after P1"})
    critique = []
    for h in ("20", "10"):
        o = own[h]
        if o["gate_passed_worse"]:
            critique.append(f"Σε {h} συνεδρίες όσα άφησα να περάσουν την πύλη μου (candidate, manual_review, διάμεση "
                            f"{o['gate_pass_median']}%) πήγαν χειρότερα από όσα μπλόκαρα ({o['gate_blocked_median']}%)· "
                            f"{o['weeks_gate_worse']} Σαββατοκύριακα στη σειρά. Η πύλη μου δεν διαλέγει σωστά.")
            break
    known20 = [m for m in own["20"]["medians"].values() if m is not None]
    # review 2026-12-04: "the worst" needs another known verdict to compare with; alone it is not the worst
    if own["20"]["medians"].get("manual_review") is not None and len(known20) >= 2 and             own["20"]["medians"]["manual_review"] == min(known20):
        critique.append("Το manual_review, που περνά την πύλη, είναι η χειρότερη ετυμηγορία μου στις 20 συνεδρίες.")
    if shadows[1]["meets_floor"] is False:
        critique.append(f"Το μοντέλο μου (AUC {auc}) είναι κάτω από το όριο {jarvis_models.MIN_AUC}: δεν το "
                        "εμπιστεύομαι ακόμα.")
    if (gate_v2 or {}).get("verdict") in (None, "collecting"):
        critique.append("Η πύλη από το v2 μαζεύει ακόμα δείγμα· δεν την παίρνω πριν αποδειχθεί.")
    return {"schema": "ecosystem.petros_weekly_review.v1", "date": today.isoformat(), "own": own, "shadows": shadows,
            "self_critique": critique, "would_adopt": would_adopt,
            "verdict": READY if would_adopt else "learning", "active_decisions_changed": False}


def render(review: dict[str, Any]) -> str:
    def v(x: Any) -> str:
        return "άγνωστο" if x is None else str(x)

    lines = [f"# Η εβδομαδιαία αυτοκριτική του Petros ({review['date']})", "",
             "Ο Petros διαβάζει τα αποτελέσματα των ετυμηγοριών του, της πύλης του προς τους traders και των shadow του "
             "και γράφει τι μαθαίνει. Τίποτα δεν αλλάζει στις ετυμηγορίες, στην ετοιμότητα ή στις εντολές.", "",
             "## Τι κατάλαβα", ""]
    lines += [f"- {line}" for line in review["self_critique"]] or ["- Τίποτα καινούριο αυτή την εβδομάδα."]
    lines += ["", "## Οι ετυμηγορίες μου και η πύλη μου (διάμεση υπέρβαση SPY %)", "",
              "| συνεδρίες | candidate | manual_review | watch | reject | περνούν | μπλοκάρονται | πέρασαν χειρότερα "
              "(εβδομάδες) |", "|---|---|---|---|---|---|---|---|"]
    for h, o in review["own"].items():
        m = o["medians"]
        lines.append(f"| {h} | " + " | ".join(v(m.get(x)) for x in VERDICTS) + f" | {v(o['gate_pass_median'])} | "
                     f"{v(o['gate_blocked_median'])} | {v(o['gate_passed_worse'])} ({o['weeks_gate_worse']}) |")
    s = {x["name"]: x for x in review["shadows"]}
    lines += ["", "## Τα shadow μου", "",
              f"- Πύλη από το Giannis v2 (το τεστ της, μία φορά): {v(s['gate_v2']['verdict'])} · συνεδρίες "
              f"{v(s['gate_v2']['sessions'])} · περνά το v2 {v(s['gate_v2']['v2_pass_mean'])} · περνά η σημερινή "
              f"{v(s['gate_v2']['live_pass_mean'])}.",
              f"- Πύλη μόνο με candidate (ένα τεστ, μία φορά): {v(s['gate_candidate']['verdict'])} · συνεδρίες "
              f"{v(s['gate_candidate']['sessions'])}.",
              f"- Μοντέλο θεμελιωδών: AUC {v(s['model']['roc_auc'])} (όριο {v(s['model'].get('floor'))}: {v(s['model']['meets_floor'])}).",
              f"- Πέντε χρόνια: η πύλη μου περνά έναντι μπλοκάρει {v(s['gate']['five_year_spread_pct'])}% · η DCF μου "
              f"{v(s['dcf']['five_year'])}.", "", "## Τι θα έπαιρνα (πρόβα: γράφεται, δεν το διαβάζει τίποτα)", ""]
    lines += [f"- {a['shadow']}: {a['change']} · {a['status']}" for a in review["would_adopt"]] or [
        "- Τίποτα: κανένα shadow δεν έχει περάσει ακόμα το δικό του τεστ, ορισμένο από πριν."]
    lines += ["", "Απόδειξη είναι μόνο ένα τεστ ορισμένο από πριν που περνά μία φορά· η εικόνα μιας εβδομάδας είναι "
                  "περιγραφή. Η υιοθέτηση γίνεται με το Claude και το ναι του ιδιοκτήτη."]
    return "\n".join(lines) + "\n"


def run(root: Path, *, today: date | None = None, write: bool = True) -> dict[str, Any]:
    read = giannis_review._read
    today = today or datetime.now(giannis_review.NEW_YORK).date()
    out = root / "output" / "petros"
    history_path = out / "weekly_review_history.json"
    history = [h for h in (read(history_path) or {}).get("weeks", []) if (h.get("date") or "") < today.isoformat()]
    history.sort(key=lambda h: h.get("date") or "", reverse=True)
    review = build(read(root / "output" / "outcome_evaluation_latest.json"),
                   gate_v2=read(root / "output" / "strategy_lab" / "petros_gate_v2_latest.json"),
                   gate_candidate=read(root / "output" / "strategy_lab" / "petros_gate_candidate_latest.json"),
                   lab=read(root / "output" / "strategy_lab" / "fundamental_rules_latest.json"),
                   model=read(root / "models" / "petros_model_fundamental_only.json"), history=history, today=today)
    if write:
        out.mkdir(parents=True, exist_ok=True)
        text = render(review)
        (out / f"weekly_review_{today.isoformat()}.md").write_text(text, encoding="utf-8")
        (out / "weekly_review_latest.md").write_text(text, encoding="utf-8")
        (out / "weekly_review_latest.json").write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
        weeks = [{"date": review["date"], "own": review["own"], "verdict": review["verdict"]}] + history
        history_path.write_text(json.dumps({"weeks": weeks}, ensure_ascii=False, indent=2), encoding="utf-8")
    return review


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    review = run(args.root)
    print(json.dumps({"date": review["date"], "verdict": review["verdict"], "critique": len(review["self_critique"])},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
