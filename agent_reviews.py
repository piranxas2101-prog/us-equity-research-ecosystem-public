"""Weekend self-reviews for every remaining agent: Yankos, Periklis, Koulis, Miltos, Sokratis, the sector agents.

Owner 2026-12-04 («κάνε το για όλους»; Giannis, Petros and Babis have their own: ``giannis_review.py``,
``petros_review.py``, ``babis_review.py``; RULES_REVIEW section 23). Every weekend (Jarvis check
``agents_weekly_review``, Saturday's nightly) each agent writes ``output/<agent>/weekly_review_<date>.md`` from the
records the ecosystem already keeps - no new measurement, no model, nothing changes:

* **Yankos, Periklis** - his live strategies (``paper_learning`` evaluation: mean excess over SPY, beat-SPY share,
  status), his own candidates as shadow trades on the same strategies, his strategy-tier verdicts, Sokratis's lessons
  for him, and the v2 split of his candidates (``trader_v2_shadow``); he would take the split only after its one-time
  pre-registered test passed (a rehearsal: his playbooks are release-manifest files, unchanged until the owner decides
  after the measurement period P1);
* **Koulis, Miltos** - their control check (what they left out against what they let through) and for how many
  weekends in a row it has said the same;
* **Sokratis** - whether his daily proposals were right (``output/sokratis/evaluation_latest.json``: avoid, prefer,
  hold a week, close the same day);
* **the sector agents** - how many packets they published, by evidence tier and against last weekend, and the
  five-year verdicts of their KPIs (``fundamental_rules_latest.json``); nothing downstream reads the packets yet.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime
import json
from pathlib import Path
from typing import Any

import giannis_review
import sokratis_suggestions

ROOT = Path(__file__).resolve().parent
AGENTS = ("yankos", "periklis", "koulis", "miltos", "sokratis", "sectors")
READY = "would adopt a proven shadow"
CHECK_GR = {"no clear difference": "δεν φαίνεται διαφορά", "insufficient_sample": "ανεπαρκές δείγμα",
            "the trades did better": "όσα πέρασα πήγαν καλύτερα", "the others did better": "όσα άφησα έξω πήγαν καλύτερα"}
NAMES = {"yankos": "Yankos", "periklis": "Periklis", "koulis": "Koulis", "miltos": "Miltos", "sokratis": "Σωκράτης",
         "sectors": "Agents των κλάδων"}


def _v(x: Any) -> str:
    return "άγνωστο" if x is None else str(x)


def _split(key: str) -> tuple[str, str]:
    agent, _, rest = key.partition(" · ")
    return agent, rest


def trader_review(agent: str, evaluation: dict[str, Any] | None, *, sokratis: dict[str, Any] | None,
                  v2: dict[str, Any] | None, history: list[dict[str, Any]], today: date) -> dict[str, Any]:
    import trader_v2_shadow

    evaluation = evaluation or {}
    signals = ((evaluation.get("signals") or {}).get("strategies")) or {}
    strategies = []
    for key, m in sorted((evaluation.get("strategies") or {}).items()):
        who, strategy = _split(key)
        if who != agent:
            continue
        candidates = signals.get(key) or {}
        strategies.append({"strategy": strategy, "trades": m.get("known"), "mean_excess_pct": m.get("mean_excess_pct"),
                           "beat_spy_pct": m.get("beat_spy_pct"), "status": m.get("status"),
                           "candidates_beat_spy_pct": candidates.get("beat_spy_pct")})
    tiers = [t for t in evaluation.get("strategy_tiers") or [] if t.get("agent") == agent]
    # review 2026-12-04: the lesson texts write "yankos" and "Yankos" alike - match without case
    lessons = sum(1 for lesson in (sokratis or {}).get("lessons") or []
                  if agent.lower() in str(lesson.get("text") or "").lower())
    critique = []
    for s in strategies:
        if s["status"] == "judged" and s["beat_spy_pct"] is not None and s["beat_spy_pct"] < 50:
            line = f"Η {s['strategy']} μου νικά τον SPY μόνο στο {s['beat_spy_pct']}% των trades"
            if s["candidates_beat_spy_pct"] is not None and s["candidates_beat_spy_pct"] > s["beat_spy_pct"]:
                line += f", ενώ τα υποψήφιά της στο {s['candidates_beat_spy_pct']}%: τα trades μου πάνε χειρότερα από τα σήματά μου"
            critique.append(line + ".")
    for t in tiers:
        if "ΠΡΟΤΑΣΗ" in str(t.get("verdict") or ""):
            critique.append(f"Για την {t.get('playbook')} · {t.get('direction')} η μέτρηση προτείνει: {t['verdict']}.")
    if lessons:
        critique.append(f"Ο Σωκράτης έχει {lessons} μαθήματα για μένα (ως μέτρηση, δεν αλλάζουν τίποτα).")
    would_adopt = []
    if (v2 or {}).get("verdict") == trader_v2_shadow.PASSED:
        would_adopt.append({"shadow": "trader_v2_shadow", "change": "short only on companies in the bottom 40% of v2",
                            "status": "rehearsal: written, nothing reads it; live only with Claude and the owner's "
                                      "yes after P1"})
    elif (v2 or {}).get("verdict") in (None, "collecting"):
        critique.append("Ο διαχωρισμός των υποψηφίων μου με το v2 μαζεύει ακόμα δείγμα· δεν τον παίρνω πριν αποδειχθεί.")
    return {"agent": agent, "date": today.isoformat(), "strategies": strategies, "tiers": tiers,
            "sokratis_lessons": lessons, "v2_verdict": (v2 or {}).get("verdict"), "self_critique": critique,
            "would_adopt": would_adopt, "verdict": READY if would_adopt else "learning",
            "active_decisions_changed": False}


def control_review(agent: str, evaluation: dict[str, Any] | None, *, history: list[dict[str, Any]],
                   today: date) -> dict[str, Any]:
    check = next((c for c in (evaluation or {}).get("control_team") or [] if c.get("check") == agent), None)
    verdict = (check or {}).get("verdict")
    weeks = 0
    if verdict is not None:
        weeks = 1
        for earlier in history:
            if earlier.get("verdict_of_check") == verdict:
                weeks += 1
            else:
                break
    critique = []
    if check:
        other, traded = check.get("other") or {}, check.get("traded") or {}
        critique.append(f"Όσα άφησα έξω: {other.get('known')} με μέση υπέρβαση {_v(other.get('mean_excess_pct'))}% · "
                        f"όσα πέρασα: {traded.get('known')} με {_v(traded.get('mean_excess_pct'))}% - "
                        f"{CHECK_GR.get(verdict, verdict)}.")
        if verdict == "no clear difference" and weeks >= 2:
            critique.append(f"Για {weeks} Σαββατοκύριακα στη σειρά δεν φαίνεται ότι η κρίση μου αλλάζει το αποτέλεσμα.")
        elif verdict == "no clear difference":
            critique.append("Δεν φαίνεται ακόμα ότι η κρίση μου αλλάζει το αποτέλεσμα.")
    return {"agent": agent, "date": today.isoformat(), "check": check, "weeks_same_verdict": weeks,
            "verdict_of_check": verdict, "self_critique": critique, "would_adopt": [], "verdict": "learning",
            "active_decisions_changed": False}


def sokratis_review(evaluation: dict[str, Any] | None, *, history: list[dict[str, Any]], today: date) -> dict[str, Any]:
    e = evaluation or {}
    avoid, prefer = e.get("avoid"), e.get("prefer")
    critique = []

    def said(action: str, cell: dict[str, Any]) -> str:
        v = sokratis_suggestions.verdict(action, cell)
        return {"right": "σωστή πρόταση", "wrong": "η πρόταση δεν βγαίνει σωστή"}.get(v) or sokratis_suggestions.VERDICT_GR[v]

    if avoid and avoid.get("mean_daily_difference_pct") is not None:
        critique.append(f"Όσα είπα «απόφυγε» πήγαν {avoid['mean_daily_difference_pct']:+.2f} μονάδες τη μέρα έναντι των "
                        f"υπολοίπων της ίδιας στρατηγικής ({avoid.get('sessions')} συνεδρίες): {said('avoid', avoid)}.")
    if prefer and prefer.get("mean_daily_difference_pct") is not None:
        critique.append(f"Όσα είπα «προτίμησε» πήγαν {prefer['mean_daily_difference_pct']:+.2f} μονάδες τη μέρα έναντι "
                        f"των υπολοίπων της ίδιας στρατηγικής: {said('prefer', prefer)}.")
    for key, title in (("hold_week", "«κράτα μια εβδομάδα»"), ("close_same_day", "«κλείσε την ίδια μέρα»")):
        cell = e.get(key) or {}
        if cell.get("sessions"):
            critique.append(f"Το {title} έβγαινε σωστό σε {cell.get('sessions_right')} από {cell['sessions']} "
                            f"συνεδρίες (μέσο {_v(cell.get('mean_daily_gain_pct'))}).")
    return {"agent": "sokratis", "date": today.isoformat(), "avoid": avoid, "prefer": prefer,
            "hold_week": e.get("hold_week"), "close_same_day": e.get("close_same_day"),
            "lessons": len(e.get("lessons") or []), "self_critique": critique, "would_adopt": [],
            "verdict": "learning", "active_decisions_changed": False}


def sector_review(batch: dict[str, Any] | None, lab: dict[str, Any] | None, *, history: list[dict[str, Any]],
                  today: date) -> dict[str, Any]:
    counts = (batch or {}).get("counts") or {}
    tiers = Counter((r.get("sector_evidence_tier") or "unknown") for r in (batch or {}).get("results") or [])
    published = counts.get("sector_context_published")
    before = next((h.get("published") for h in history if h.get("published") is not None), None)
    kpis = {name: (cell or {}).get("verdict")
            for name, cell in (((lab or {}).get("sector_kpis") or {}).get("factors") or {}).items()
            if not name.endswith("_in_sub")}
    critique = [f"Δημοσίευσα {_v(published)} πακέτα (πριν μια εβδομάδα {_v(before)}); "
                f"{_v(counts.get('sector_context_unroutable'))} εταιρείες δεν είχαν κλάδο να δρομολογηθούν."
                if published is not None else "Δεν ξέρω πόσα πακέτα δημοσίευσα αυτή την εβδομάδα (άγνωστο)."]
    passing = [name for name, verdict in kpis.items() if str(verdict).startswith("passes")]
    if passing:
        critique.append("Στα πέντε χρόνια περνούν τα KPIs μου: " + ", ".join(passing) + ".")
    critique.append("Ακόμα κανείς πιο κάτω δεν διαβάζει τα πακέτα μου για να αποφασίσει (ενότητα 21).")
    return {"agent": "sectors", "date": today.isoformat(), "published": published,
            "published_change": None if published is None or before is None else published - before,
            "tiers": dict(tiers), "kpi_verdicts": kpis, "self_critique": critique, "would_adopt": [],
            "verdict": "learning", "active_decisions_changed": False}


def render(review: dict[str, Any]) -> str:
    agent = review["agent"]
    lines = [f"# Η εβδομαδιαία αυτοκριτική: {NAMES[agent]} ({review['date']})", "",
             "Διαβάζω ό,τι μετριέται ήδη για μένα και γράφω τι μαθαίνω. Τίποτα δεν αλλάζει.", "", "## Τι κατάλαβα", ""]
    lines += [f"- {line}" for line in review["self_critique"]] or ["- Τίποτα καινούριο αυτή την εβδομάδα."]
    if agent in ("yankos", "periklis"):
        lines += ["", "## Οι στρατηγικές μου (ώριμα trades)", "",
                  "| στρατηγική | trades | υπέρβαση SPY % | νίκησαν SPY % | υποψήφια: νίκησαν SPY % | κατάσταση |",
                  "|---|---|---|---|---|---|"]
        lines += [f"| {s['strategy']} | {_v(s['trades'])} | {_v(s['mean_excess_pct'])} | {_v(s['beat_spy_pct'])} | "
                  f"{_v(s['candidates_beat_spy_pct'])} | {_v(s['status'])} |" for s in review["strategies"]]
        lines += ["", f"Διαχωρισμός με το v2 (το τεστ του): {_v(review['v2_verdict'])}."]
    if agent == "sectors":
        lines += ["", f"Πακέτα ανά στάθμη τεκμηρίωσης: {review['tiers'] or 'άγνωστο'} · αλλαγή στην εβδομάδα: "
                      f"{_v(review['published_change'])} · KPIs στα πέντε χρόνια: {review['kpi_verdicts'] or 'άγνωστο'}."]
    lines += ["", "## Τι θα έπαιρνα (πρόβα: γράφεται, δεν το διαβάζει τίποτα)", ""]
    lines += [f"- {a['shadow']}: {a['change']} · {a['status']}" for a in review["would_adopt"]] or [
        "- Τίποτα: κανένα shadow μου δεν έχει περάσει ακόμα το δικό του τεστ, ορισμένο από πριν."]
    return "\n".join(lines) + "\n"


def run(root: Path, *, today: date | None = None, write: bool = True) -> dict[str, Any]:
    read = giannis_review._read
    today = today or datetime.now(giannis_review.NEW_YORK).date()
    evaluation = read(root / "output" / "paper_learning" / "evaluation_latest.json")
    sokratis = read(root / "output" / "sokratis" / "evaluation_latest.json")
    v2 = read(root / "output" / "strategy_lab" / "trader_v2_shadow_latest.json")
    lab = read(root / "output" / "strategy_lab" / "fundamental_rules_latest.json")
    batch = read(root / "output" / "fundamental_control_plane_batch_latest.json")
    reviews = {}
    for agent in AGENTS:
        out = root / "output" / agent
        history_path = out / "weekly_review_history.json"
        history = [h for h in (read(history_path) or {}).get("weeks", []) if (h.get("date") or "") < today.isoformat()]
        history.sort(key=lambda h: h.get("date") or "", reverse=True)
        if agent in ("yankos", "periklis"):
            review = trader_review(agent, evaluation, sokratis=sokratis, v2=v2, history=history, today=today)
        elif agent in ("koulis", "miltos"):
            review = control_review(agent, evaluation, history=history, today=today)
        elif agent == "sokratis":
            review = sokratis_review(sokratis, history=history, today=today)
        else:
            review = sector_review(batch, lab, history=history, today=today)
        reviews[agent] = review
        if write:
            out.mkdir(parents=True, exist_ok=True)
            text = render(review)
            (out / f"weekly_review_{today.isoformat()}.md").write_text(text, encoding="utf-8")
            (out / "weekly_review_latest.md").write_text(text, encoding="utf-8")
            (out / "weekly_review_latest.json").write_text(json.dumps(review, ensure_ascii=False, indent=2),
                                                           encoding="utf-8")
            keep = {"date": review["date"], "verdict_of_check": review.get("verdict_of_check"),
                    "published": review.get("published")}
            history_path.write_text(json.dumps({"weeks": [keep] + history}, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    summary = {"schema": "ecosystem.agent_weekly_reviews.v1", "date": today.isoformat(), "reviews": reviews,
               "verdict": READY if any(r["verdict"] == READY for r in reviews.values()) else "learning",
               "active_decisions_changed": False}
    if write:
        out = root / "output" / "agent_reviews"
        out.mkdir(parents=True, exist_ok=True)
        (out / "weekly_latest.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    summary = run(args.root)
    print(json.dumps({"date": summary["date"], "verdict": summary["verdict"],
                      "agents": {a: len(r["self_critique"]) for a, r in summary["reviews"].items()}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
