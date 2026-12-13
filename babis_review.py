"""Babis's weekend review: his membership, his risk level, his classification desk and the five-year lab. Nothing changes.

Owner 2026-12-04 («φτιάξε και την εβδομαδιαία αυτοκριτική του Babis»; as Giannis's and Petros's; RULES_REVIEW
section 20). Every weekend (Jarvis check ``babis_weekly_review``, Saturday's nightly) Babis writes
``output/babis/weekly_review_<date>.md``:

* **membership bookkeeping** - ``output/shortlist_membership.json`` against tonight's shortlist: active members,
  shortlist names that are not members (they meet the entry threshold every night instead of the exit band), and the
  week's additions and removals; how many weekends in a row had no addition at all (found 2026-12-04: none recorded
  since the seed of 2026-10-01 while 285 names entered the shortlist);
* **membership record** - over the last ``LOOKBACK`` entry sessions with a whole ``HORIZON``-session window: the median
  excess over SPY of the members against the eligible companies left out (``universe_eligibility``);
* **risk level record** - the same sessions, by the risk level he set (Low, Medium, High) on the shortlist;
* **classification desk** - open disagreements (``output/classification_review_latest.json``) and the change since
  his last review;
* **five years** - the membership band and each risk flag (``fundamental_rules_latest.json``, section ``babis``);
* **self-critique** - plain sentences; **to propose** - the flags the five-year lab finds reversed (an owner's change,
  after the measurement period P1). Babis has no pre-registered shadow yet, so he would adopt nothing.
* **shadow risk level** (Babis review 2026-12-12, RULES_REVIEW section 20) - ``risk_level_shadow`` on the archived
  shortlist rows (from the 2026-12-13 nightly on): "Unknown" with too few inputs, no debt/equity flag. Pre-registered:
  Low minus Unknown, mean over entry sessions of the median 10-session excess over SPY, judged once there are
  ``SHADOW_MIN_SESSIONS`` sessions; it passes at >= ``SHADOW_MIN_POINTS`` points. Measured only; adopting it is the
  owner's call after P1.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import statistics
from typing import Any

import giannis_review
import giannis_v2

ROOT = Path(__file__).resolve().parent
HORIZON = giannis_v2.HORIZON
LOOKBACK = 20
LEVELS = ("Low", "Medium", "High")
SAME_POINTS = 0.5  # Medium within half a point of Low reads as "no worse" (the control margin)
READY = "would adopt a proven shadow"
SHADOW_LEVELS = ("Low", "Medium", "High", "Unknown")
SHADOW_MIN_SESSIONS = 20
SHADOW_MIN_POINTS = 0.5


def _day(value: Any) -> str | None:
    """The event's date, or None for a non-date stamp (the 2026-10-01 seed events say "seed_from_...")."""
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def bookkeeping(state: dict[str, Any] | None, shortlist: dict[str, Any] | None, *, today: date) -> dict[str, Any]:
    names = {str(r.get("ticker") or "").upper() for r in (shortlist or {}).get("shortlist") or [] if r.get("ticker")}
    if state is None:
        return {"active_members": None, "shortlist": len(names) if shortlist else None, "shortlist_not_members": None,
                "added_7d": None, "removed_7d": None}
    active = {t for t, m in (state.get("members") or {}).items() if (m or {}).get("status") == "active"}
    since = (today - timedelta(days=7)).isoformat()
    recent = [e for e in state.get("events") or [] if _day(e.get("at")) is not None and _day(e.get("at")) >= since]
    return {"active_members": len(active), "shortlist": len(names) if shortlist else None,
            "shortlist_not_members": len(names - active) if shortlist else None,
            "added_7d": sum(e.get("event") == "added" for e in recent),
            "removed_7d": sum(e.get("event") == "removed" for e in recent)}


def _medians(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def membership_record(runs_dir: Path, frames: Any, lookback: int = LOOKBACK) -> dict[str, Any] | None:
    """Members against the eligible companies left out: per session median excess, then the mean over sessions."""
    import pandas as pd

    spy = frames("SPY")
    if spy is None or not len(spy):
        return None
    sessions = list(spy.index.date)
    eligible = giannis_v2.session_runs(runs_dir, sessions, "universe_eligibility_latest.json")
    lists = giannis_v2.session_runs(runs_dir, sessions, "babis_shortlist_latest.json")
    usable = [s for s in sorted(set(eligible) & set(lists)) if sessions.index(s) + HORIZON - 1 < len(sessions)]
    rows = []
    for session in usable[-lookback:]:
        try:
            symbols = json.loads(eligible[session].read_text(encoding="utf-8")).get("eligible_symbols") or []
            members = {str(r.get("ticker") or "").upper()
                       for r in json.loads(lists[session].read_text(encoding="utf-8")).get("shortlist") or []}
        except (OSError, ValueError):
            continue
        end = sessions[sessions.index(session) + HORIZON - 1]
        start_ts, end_ts = pd.Timestamp(session), pd.Timestamp(end)
        bench = float(spy["Close"].loc[end_ts]) / float(spy["Open"].loc[start_ts]) - 1
        inside, outside = [], []
        for symbol in symbols:
            frame = frames(str(symbol))
            if frame is None or start_ts not in frame.index or end_ts not in frame.index:
                continue
            o = float(frame["Open"].loc[start_ts])
            if not o > 0:
                continue
            excess = (float(frame["Close"].loc[end_ts]) / o - 1 - bench) * 100
            (inside if str(symbol).upper() in members else outside).append(excess)
        if inside and outside:
            rows.append((session.isoformat(), _medians(inside), _medians(outside)))
    if not rows:
        return None
    return {"sessions": len(rows), "through": rows[-1][0],
            "member_median": round(statistics.fmean(r[1] for r in rows), 3),
            "non_member_median": round(statistics.fmean(r[2] for r in rows), 3),
            "member_minus_non_member": round(statistics.fmean(r[1] - r[2] for r in rows), 3)}


def shadow_risk_record(runs_dir: Path, frames: Any) -> dict[str, Any] | None:
    """The shadow risk level on the archived shortlist: per entry session the median excess by level, then means."""
    import pandas as pd

    spy = frames("SPY")
    if spy is None or not len(spy):
        return None
    sessions = list(spy.index.date)
    lists = giannis_v2.session_runs(runs_dir, sessions, "babis_shortlist_latest.json")
    per: dict[str, list[float]] = {level: [] for level in SHADOW_LEVELS}
    gaps: list[float] = []
    counted = 0
    for session in sorted(lists):
        start = sessions.index(session)
        if start + HORIZON - 1 >= len(sessions):
            continue
        try:
            rows = json.loads(lists[session].read_text(encoding="utf-8")).get("shortlist") or []
        except (OSError, ValueError):
            continue
        if not any(r.get("risk_level_shadow") in SHADOW_LEVELS for r in rows):
            continue  # before the shadow field existed: unknown, left out
        start_ts, end_ts = pd.Timestamp(session), pd.Timestamp(sessions[start + HORIZON - 1])
        bench = float(spy["Close"].loc[end_ts]) / float(spy["Open"].loc[start_ts]) - 1
        by_level: dict[str, list[float]] = {level: [] for level in SHADOW_LEVELS}
        for row in rows:
            level = row.get("risk_level_shadow")
            frame = frames(str(row.get("ticker") or ""))
            if level not in by_level or frame is None or start_ts not in frame.index or end_ts not in frame.index:
                continue
            o = float(frame["Open"].loc[start_ts])
            if o > 0:
                by_level[level].append((float(frame["Close"].loc[end_ts]) / o - 1 - bench) * 100)
        counted += 1
        medians = {level: statistics.median(v) for level, v in by_level.items() if v}
        for level, value in medians.items():
            per[level].append(value)
        if "Low" in medians and "Unknown" in medians:
            gaps.append(medians["Low"] - medians["Unknown"])
    if not counted:
        return None
    low_minus_unknown = round(statistics.fmean(gaps), 3) if gaps else None
    verdict = ("collecting" if len(gaps) < SHADOW_MIN_SESSIONS else
               "passes" if low_minus_unknown is not None and low_minus_unknown >= SHADOW_MIN_POINTS else "fails")
    return {"sessions": counted, "sessions_with_both": len(gaps),
            "medians": {level: round(statistics.fmean(v), 3) if v else None for level, v in per.items()},
            "low_minus_unknown": low_minus_unknown, "verdict": verdict}


def risk_record(runs_dir: Path, frames: Any, lookback: int = LOOKBACK) -> dict[str, Any] | None:
    found = giannis_v2.archived_entries(runs_dir, frames, "giannis_rule_based_latest.json",
                                        lambda row: row.get("risk_level") in LEVELS,
                                        lambda row: {"risk": row.get("risk_level")}, last=lookback)
    per: dict[str, list[float]] = {level: [] for level in LEVELS}
    for _, items in found:
        for level in LEVELS:
            values = [i["excess"] for i in items if i.get("risk") == level and i.get("excess") is not None]
            if values:
                per[level].append(statistics.median(values))
    if not found:
        return None
    return {"sessions": len(found),
            "medians": {level: round(statistics.fmean(v), 3) if v else None for level, v in per.items()}}


def build(*, book: dict[str, Any], record: dict[str, Any] | None, risk: dict[str, Any] | None,
          desk: dict[str, Any] | None, lab: dict[str, Any] | None, history: list[dict[str, Any]],
          today: date, shadow: dict[str, Any] | None = None) -> dict[str, Any]:
    weeks_without = 0
    if book.get("added_7d") == 0:
        weeks_without = 1
        for earlier in history:
            if earlier.get("added_7d") == 0:
                weeks_without += 1
            else:
                break
    desk_open = (desk or {}).get("open")
    desk_before = next((h.get("desk_open") for h in history if h.get("desk_open") is not None), None)
    babis_lab = (lab or {}).get("babis") or {}
    flags = {name: (by_h.get("60") or {}) for name, by_h in (babis_lab.get("flags") or {}).items()}
    reversed_flags = [{"flag": name, "spread_pct": s.get("spread_pct"), "ci95_pct": s.get("ci95_pct")}
                      for name, s in flags.items()
                      if s.get("ci95_pct") and s["ci95_pct"][1] < 0]  # "without" did worse than "with": wrong way
    critique = []
    if book.get("shortlist_not_members"):
        critique.append(f"{book['shortlist_not_members']} ονόματα της λίστας μου δεν είναι καταγραμμένα μέλη: γι' αυτά "
                        "ισχύει κάθε νύχτα το όριο εισόδου αντί για τη ζώνη παραμονής. Η καταγραφή μου δεν στέκει.")
    if weeks_without:
        critique.append(f"Καμία είσοδος καταγραμμένη για {weeks_without} εβδομάδες στη σειρά.")
    if record and record.get("member_minus_non_member") is not None:
        word = "καλύτερα" if record["member_minus_non_member"] > 0 else "χειρότερα"
        critique.append(f"Τα μέλη μου πήγαν {word} από όσες επιλέξιμες εταιρείες άφησα έξω "
                        f"({record['member_minus_non_member']:+.2f} μονάδες σε {HORIZON} συνεδρίες, "
                        f"{record['sessions']} συνεδρίες).")
    medians = (risk or {}).get("medians") or {}
    if medians.get("Low") is not None and medians.get("Medium") is not None             and medians["Medium"] >= medians["Low"] - SAME_POINTS:
        # review 2026-12-04: the five-year clause is read from the lab, never written in advance
        five = ((babis_lab.get("low_vs_medium") or {}).get("60") or {})
        ci = five.get("ci95_pct")
        if five.get("spread_pct") is None or not ci:
            years = "στα πέντε χρόνια: άγνωστο"
        elif ci[0] > 0:
            years = f"στα πέντε χρόνια οι Low πήγαν καλύτερα ({five['spread_pct']:+.2f}% στις 60 συνεδρίες) - το παρακολουθώ"
        else:
            years = f"ούτε στα πέντε χρόνια υπάρχει σαφής διαφορά ({five['spread_pct']:+.2f}%, 95% {ci})"
        critique.append(f"Οι Medium μου πήγαν σχεδόν όσο οι Low αυτή την περίοδο ({medians['Medium']:+.2f} έναντι "
                        f"{medians['Low']:+.2f}%)· {years}.")
    if medians.get("High") is not None and medians.get("Low") is not None and medians["High"] < medians["Low"]:
        critique.append(f"Οι High μου πήγαν χειρότερα από τις Low ({medians['High']:+.2f} έναντι "
                        f"{medians['Low']:+.2f}%): το High στέκει.")
    for f in reversed_flags:
        if f["flag"] == "high_debt_to_equity":
            critique.append(f"Το σημάδι «χρέος/ίδια > 150» δουλεύει ανάποδα στα πέντε χρόνια ({f['spread_pct']:+.2f}%): "
                            "δεν πρέπει να ανεβάζει το ρίσκο. Το προτείνω στον ιδιοκτήτη.")
    if desk_open is not None and desk_before is not None and desk_open != desk_before:
        critique.append(f"Ο έλεγχος κατηγοριοποίησης έχει {desk_open} ανοιχτά (πριν μια εβδομάδα {desk_before}).")
    return {"schema": "ecosystem.babis_weekly_review.v1", "date": today.isoformat(), "bookkeeping": book,
            "weeks_without_additions": weeks_without, "membership_record": record, "risk_record": risk,
            "desk_open": desk_open, "five_year": {"membership": babis_lab.get("membership"), "flags": flags},
            "shadow_risk": shadow,
            "self_critique": critique,
            "to_propose": [f for f in reversed_flags if f["flag"] == "high_debt_to_equity"],
            "would_adopt": [], "verdict": "learning", "active_decisions_changed": False}


def render(review: dict[str, Any]) -> str:
    def v(x: Any) -> str:
        return "άγνωστο" if x is None else str(x)

    b = review["bookkeeping"]
    rec = review.get("membership_record") or {}
    risk = (review.get("risk_record") or {}).get("medians") or {}
    lines = [f"# Η εβδομαδιαία αυτοκριτική του Babis ({review['date']})", "",
             "Ο Babis διαβάζει τη λίστα του, το επίπεδο ρίσκου που βάζει, τον έλεγχο κατηγοριοποίησης και το εργαστήριο "
             "πέντε ετών και γράφει τι μαθαίνει. Τίποτα δεν αλλάζει.", "", "## Τι κατάλαβα", ""]
    lines += [f"- {line}" for line in review["self_critique"]] or ["- Τίποτα καινούριο αυτή την εβδομάδα."]
    lines += ["", "## Η λίστα μου", "",
              f"- Ενεργά μέλη {v(b.get('active_members'))} · λίστα απόψε {v(b.get('shortlist'))} · ονόματα της λίστας "
              f"εκτός μελών {v(b.get('shortlist_not_members'))} · εβδομάδα: είσοδοι {v(b.get('added_7d'))}, έξοδοι "
              f"{v(b.get('removed_7d'))} · εβδομάδες χωρίς είσοδο {review['weeks_without_additions']}.",
              f"- Μέλη έναντι επιλέξιμων εκτός ({HORIZON} συνεδρίες, {v(rec.get('sessions'))} συνεδρίες ως "
              f"{v(rec.get('through'))}): {v(rec.get('member_median'))}% έναντι {v(rec.get('non_member_median'))}% · "
              f"διαφορά {v(rec.get('member_minus_non_member'))}.", "",
              f"## Το επίπεδο ρίσκου μου (διάμεση υπέρβαση SPY %, {HORIZON} συνεδρίες)", "",
              "| Low | Medium | High |", "|---|---|---|", " | ".join(v(risk.get(x)) for x in LEVELS).join(["| ", " |"]),
              "", f"Έλεγχος κατηγοριοποίησης: ανοιχτά {v(review.get('desk_open'))}.", "",
              "## Τι θα πρότεινα στον ιδιοκτήτη (μετά την περίοδο μέτρησης)", ""]
    lines += [f"- Να μην ανεβάζει το ρίσκο το σημάδι {p['flag']} (πέντε χρόνια {v(p['spread_pct'])}%, 95% "
              f"{v(p['ci95_pct'])})." for p in review["to_propose"]] or ["- Τίποτα αυτή την εβδομάδα."]
    sh = review.get("shadow_risk") or {}
    shm = sh.get("medians") or {}
    lines += ["", f"## Shadow: επίπεδο ρίσκου με «Unknown» και χωρίς χρέος/ίδια ({HORIZON} συνεδρίες)", "",
              "| Low | Medium | High | Unknown |", "|---|---|---|---|",
              " | ".join(v(shm.get(x)) for x in SHADOW_LEVELS).join(["| ", " |"]), "",
              f"- Low μείον Unknown: {v(sh.get('low_minus_unknown'))} μονάδες σε {v(sh.get('sessions_with_both'))} "
              f"συνεδρίες (κρίνεται στις {SHADOW_MIN_SESSIONS}, περνά με ≥ {SHADOW_MIN_POINTS}) · "
              f"{v(sh.get('verdict'))}. Μόνο μέτρηση: δεν αλλάζει το ζωντανό επίπεδο.",
              "", "Το shadow δεν το υιοθετώ μόνος: η απόφαση είναι του ιδιοκτήτη μετά την περίοδο μέτρησης. "
              "Άγνωστο μένει άγνωστο."]
    return "\n".join(lines) + "\n"


def run(root: Path, *, frames: Any = None, today: date | None = None, write: bool = True) -> dict[str, Any]:
    read = giannis_review._read
    today = today or datetime.now(giannis_review.NEW_YORK).date()
    out = root / "output" / "babis"
    history_path = out / "weekly_review_history.json"
    history = [h for h in (read(history_path) or {}).get("weeks", []) if (h.get("date") or "") < today.isoformat()]
    history.sort(key=lambda h: h.get("date") or "", reverse=True)
    if frames is None:
        import holding_shadow as hs

        frames = hs.store_frames(root / "data" / "price_history")
    runs = root / "output" / "runs"
    review = build(book=bookkeeping(read(root / "output" / "shortlist_membership.json"),
                                    read(root / "output" / "babis_shortlist_latest.json"), today=today),
                   record=membership_record(runs, frames), risk=risk_record(runs, frames),
                   shadow=shadow_risk_record(runs, frames),
                   desk=read(root / "output" / "classification_review_latest.json"),
                   lab=read(root / "output" / "strategy_lab" / "fundamental_rules_latest.json"), history=history,
                   today=today)
    if write:
        out.mkdir(parents=True, exist_ok=True)
        text = render(review)
        (out / f"weekly_review_{today.isoformat()}.md").write_text(text, encoding="utf-8")
        (out / "weekly_review_latest.md").write_text(text, encoding="utf-8")
        (out / "weekly_review_latest.json").write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
        weeks = [{"date": review["date"], "added_7d": review["bookkeeping"].get("added_7d"),
                  "desk_open": review["desk_open"]}] + history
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
