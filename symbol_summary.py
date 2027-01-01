"""One stock in one screen (owner 2027-01-01): what each agent says, in Greek words, for the Control Center.

Pure and read-only: it only names what the frozen run already holds. No score, verdict or limit is computed here. A
missing value stays ``None`` / "άγνωστο"; a value without a Greek word is shown as it was written.
Design: ``docs/superpowers/specs/2027-01-01-control-center-symbol-page-design.md``.
"""
from __future__ import annotations

from typing import Any

UNKNOWN = "άγνωστο"
TIER_GR = {"Core Watchlist": "Στις κορυφαίες", "Selective Watchlist": "Στις επιλεγμένες",
           "Speculative Monitor": "Μόνο παρακολούθηση", "Avoid For Now": "Όχι τώρα"}
RISK_GR = {"Low": "Χαμηλό ρίσκο", "Medium": "Μέτριο ρίσκο", "High": "Υψηλό ρίσκο"}
PETROS_GR = {"candidate": "Υποψήφια", "watch": "Παρακολουθεί", "manual_review": "Θέλει ανθρώπινο έλεγχο",
             "reject": "Την απορρίπτει"}
# read from the price multiples (priced_in_assessment.py), never from the valuation: the words must say so
PRICED_GR = {"underpricing_candidate": "Δείκτες τιμής: ίσως φτηνή", "overpricing_candidate": "Δείκτες τιμής: ίσως ακριβή",
             "balanced": "Δείκτες τιμής: ούτε φτηνή ούτε ακριβή", "not_assessed": "Δείκτες τιμής: άγνωστο"}
BLOCKER_GR = {"stale_income_statement_period": "παλιά κατάσταση αποτελεσμάτων", "revenue_missing": "λείπουν τα έσοδα",
              "insufficient_core_financial_coverage": "λίγα βασικά στοιχεία", "period_missing": "λείπει η περίοδος",
              "fresh_primary_evidence_missing": "λείπουν πρόσφατα στοιχεία από την πηγή", "high_risk": "υψηλό ρίσκο",
              "unsupported_instrument": "δεν είναι κοινή μετοχή", "valuation_missing": "λείπει η αποτίμηση",
              "priced_in_not_assessed": "άγνωστο τι έχει ήδη η τιμή"}
SAID_BY_THE_VERDICT = {"verdict_not_execution_candidate"}  # repeats the verdict beside it
PLAYBOOK_GR = {"support_bounce_swing": "Αναπήδηση από στήριξη", "controlled_breakout_swing": "Ελεγχόμενη διάσπαση",
               "rsi2_mean_reversion": "Επιστροφή μετά από υπερβολή (RSI 2)",
               "failed_breakdown_reclaim": "Αποτυχημένη πτώση κάτω από στήριξη",
               "failed_breakout_reversal": "Αποτυχημένη διάσπαση προς τα πάνω",
               "mean_reversion_overextension": "Επιστροφή μετά από υπερέκταση",
               "gap_continuation": "Συνέχεια μετά από κενό", "gap_fade": "Κλείσιμο του κενού",
               "momentum_12_1": "Ορμή 12 μηνών", "high_52w_breakout": "Κοντά στο υψηλό του έτους",
               "pre_run_breakout_confirmation": "Επιβεβαίωση πριν τη διάσπαση",
               "early_accumulation_swing": "Πρώιμη συσσώρευση",
               "volatility_compression_breakout": "Διάσπαση μετά από ηρεμία"}
FIELD_GR = {"atm_shelf_warrants_convertibles": "πιθανή έκδοση νέων μετοχών", "catalyst_direction": "κατεύθυνση του καταλύτη",
            "catalyst_category_id": "είδος του καταλύτη", "cash": "ταμείο", "debt": "χρέος", "market_cap": "κεφαλαιοποίηση",
            "sector_id": "τομέας", "debt_to_equity": "χρέος προς ίδια κεφάλαια",
            "fresh_primary_data": "πρόσφατα στοιχεία από την πηγή", "earnings_growth": "αύξηση κερδών",
            "forward_pe": "μελλοντικό P/E", "roe": "απόδοση ιδίων κεφαλαίων", "revenue_growth": "αύξηση εσόδων",
            "current_ratio": "γενική ρευστότητα", "gross_margin": "μικτό περιθώριο", "profit_margin": "καθαρό περιθώριο"}
FIGURES = (("revenue_ttm", "έσοδα 12 μηνών"), ("net_income_ttm", "κέρδη 12 μηνών"), ("cash", "ταμείο"), ("debt", "χρέος"))
HELD_KEYS = ("agent", "direction", "result_pct", "stop_pct", "sessions_held", "horizon_sessions", "opened_session", "expires")


def _say(words: dict[str, str], value: Any) -> str:
    return UNKNOWN if value in (None, "") else words.get(str(value), str(value).replace("_", " "))


def _giannis(data: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    why = []
    risk, coverage = data.get("risk_level"), data.get("fundamental_coverage")
    if risk:
        why.append(RISK_GR.get(risk, f"Ρίσκο: {risk}"))
    if coverage is not None:
        why.append(f"κάλυψη κανόνων {int(coverage)}%")  # Babis's rules that could be answered, not the raw figures
    if any(facts.get(key) is None for key, _ in FIGURES):
        why.append("λείπουν βασικά νούμερα")
    why += [_say(BLOCKER_GR, b) for b in data.get("financial_blockers") or []]
    return {"agent": "Giannis", "verdict": _say(TIER_GR, data.get("giannis_tier")), "score": data.get("score_final"),
            "why": ", ".join(why)}


def _petros(data: dict[str, Any]) -> dict[str, Any]:
    why = [_say(PRICED_GR, data["priced_in_status"])] if data.get("priced_in_status") else []
    why += [_say(BLOCKER_GR, b) for b in data.get("decision_blockers") or [] if b not in SAID_BY_THE_VERDICT]
    return {"agent": "Petros", "verdict": _say(PETROS_GR, data.get("petros_verdict")), "score": data.get("petros_score"),
            "why": ", ".join(why)}


def _names(rows: list[dict[str, Any]]) -> str:
    first = _say(PLAYBOOK_GR, rows[0].get("playbook_name"))
    return first + (f" και {len(rows) - 1} ακόμη" if len(rows) > 1 else "")


def _trader(name: str, rows: list[dict[str, Any]] | None) -> dict[str, Any]:
    """The most positive verdict of a trader's strategies: candidate, then watch, then any other word, then reject."""
    def answer(verdict: str, why: str = "", short: str | None = None) -> dict[str, Any]:
        return {"agent": name, "verdict": verdict, "score": None, "why": why, "short": short or verdict.lower()}

    if rows is None:
        return answer(UNKNOWN)
    if not rows:
        return answer("Δεν την εξέτασε")
    verdicts = [r.get("signal_verdict") for r in rows]
    others = [v for v in verdicts if v not in ("candidate", "watch", "reject")]
    best = next((v for v in ("candidate", "watch", *others) if v in verdicts), "reject")
    if best == "reject":
        return answer("Καμία στρατηγική δεν ταιριάζει", short="καμία")
    chosen = [r for r in rows if r.get("signal_verdict") == best]
    sides = {side: [r for r in chosen if r.get("trade_direction") == side] for side in ("long", "short")}
    both = bool(sides["long"] and sides["short"])
    why = ", ".join(f"{side}: {_names(found)}" for side, found in sides.items()) if both else _names(chosen)
    if best == "candidate":
        side = "long και για short" if both else next((s for s, found in sides.items() if found), None)
        return answer(f"Υποψήφια για {side}" if side else "Υποψήφια", why, "long και short" if both else side)
    return answer(_say({"watch": "Παρακολουθεί"}, best), why)


def _held(ticker: str, report: dict[str, Any] | None) -> dict[str, Any]:
    """The positions of the latest session report; ``positions`` is None when no report says it."""
    positions = (report or {}).get("held_positions")
    return {"session_date": (report or {}).get("session_date"),
            "positions": None if positions is None else [{k: p.get(k) for k in HELD_KEYS} for p in positions
                                                         if p.get("ticker") == ticker]}


def list_row(record: dict[str, Any], positions: list[dict[str, Any]] | None) -> dict[str, Any]:
    """One line of the list of symbols, in the same words as the symbol's own page (``positions``: None = unknown)."""
    traders = record.get("other_agents") or {}
    said = [_trader(name, traders.get(name)) for name in ("yankos", "periklis")]
    return {"yankos": said[0]["short"], "periklis": said[1]["short"],
            "trader_candidate": any(s["verdict"].startswith("Υποψήφια") for s in said),
            "petros_candidate": (record.get("petros") or {}).get("petros_verdict") == "candidate",
            "held": None if positions is None else [p.get("result_pct") for p in positions]}


def summarize(ticker: str, record: dict[str, Any] | None, report: dict[str, Any] | None) -> dict[str, Any]:
    held = _held(ticker, report)
    if record is None:
        return {"held": held, "agents": [], "figures": [], "unknown": [], "valuation": None, "currency": None}
    babis, giannis, petros = (record.get(k) or {} for k in ("babis", "giannis", "petros"))
    facts, traders = babis.get("facts") or {}, record.get("other_agents") or {}
    unknown = list(dict.fromkeys([*(babis.get("unknown_fields") or []), *(giannis.get("unknown_fields") or [])]))
    span = petros.get("valuation_range") or {}
    currency = (giannis.get("sec_analysis") or {}).get("currency")
    return {"held": held,
            "agents": [_giannis(giannis, facts), _petros(petros), _trader("Yankos", traders.get("yankos")),
                       _trader("Periklis", traders.get("periklis"))],
            "figures": [{"label": label, "value": facts.get(key)} for key, label in FIGURES],
            "currency": currency, "unknown": [_say(FIELD_GR, field) for field in unknown],
            "valuation": {"price": (petros.get("deterministic_valuation") or {}).get("current_price"),
                          **{k: span.get(k) for k in ("low", "base", "high")}, "currency": currency}}
