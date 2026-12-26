"""Giannis explains a results release: fixed rules on the figures the reader proved, no model (owner 2026-12-23).

The same figures always give the same short Greek sentences: revenue against the same quarter a year earlier, whether
growth is faster or slower than in the quarter before, profit or loss, the net margin, a warning when profit and
revenue move far apart, and what stayed unknown. The steps are those of ``periodic_results``: 5 points for the pace, 2
for the margin. A figure the 10-Q contradicted counts as unknown. Nothing is compared with analysts' estimates: we have
none.

For a held company ``view`` says whether the figures go with the position or against it. It is a description: no
score, limit, candidate, order or exit reads it, and Giannis's score does not change.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import periodic_results as pr
import press_release_reader as prr

FLAT_PCT = 1.0         # a change this small is called no change
BIG_PCT = 300.0        # beyond it a percentage says less than the two amounts
ONE_OFF_PCT = 25.0     # profit moving this much against the direction of revenue
ONE_OFF_POINTS = 10.0  # or the net margin moving this much: look for a one-off amount
NAMES = {"revenue": "έσοδα", "net_income": "κέρδη", "eps_diluted": "κέρδη ανά μετοχή"}


def number(value: float, decimals: int) -> str:
    return f"{value:.{decimals}f}".replace(".", ",")


def percent(value: float) -> str:
    return ("+" if value >= 0 else "") + number(value, 1) + "%"


def money(value: float, currency: str | None = None) -> str:
    """Three digits, as a person would say it: 19,4 δισ., 2,44 δισ., 857 χιλ."""
    amount = float(f"{abs(value):.3g}")  # rounded first: 999.96 million is a billion
    scale, unit = next(((s, u) for s, u in ((1e9, " δισ."), (1e6, " εκατ."), (1e3, " χιλ.")) if amount >= s), (1.0, ""))
    amount /= scale
    said = number(amount, 0 if amount >= 100 else 1 if amount >= 10 else 2)
    if "," in said:
        said = said.rstrip("0").rstrip(",")
    return said + unit + (f" {currency}" if currency and currency != "USD" else "")


def _change(figure: dict[str, Any]) -> float:
    return (figure["current"] - figure["prior"]) / abs(figure["prior"]) * 100


def _sign(value: float, flat: float) -> int:
    return 0 if abs(value) < flat else 1 if value > 0 else -1


def previous_growth(raw: dict[str, Any] | None, filed: date, figure: dict[str, Any]) -> float | None:
    """Revenue growth of the period before the new one, as the SEC held it the day before the release."""
    if not raw or not figure.get("prior_end"):
        return None
    period = figure["period"]
    series = pr.discrete(pr.concept_facts(raw, pr.FLOWS["revenue"], filed - timedelta(days=1)))[period]
    end = date.fromisoformat(figure["prior_end"]) + timedelta(days=365 - (182 if period == "half" else 91))
    now, before = pr._near_key(series, end), pr._near_key(series, end - timedelta(days=365))
    return None if now is None or before is None or before <= 0 else (now - before) / before * 100


def direction(figure: dict[str, Any]) -> int | None:
    """1 up, -1 down, 0 no real change, ``None`` when the printed rounding hides which: "25" against 25.4."""
    rounding = figure.get("step", 0.0) / (1 if figure.get("anchored") is False else 2)  # there last year is rounded too
    moved, flat = abs(figure["current"] - figure["prior"]), FLAT_PCT / 100 * abs(figure["prior"])
    if moved + rounding < flat:
        return 0
    if moved <= rounding:
        return None
    return _sign(_change(figure), FLAT_PCT)


def period_words(figure: dict[str, Any]) -> str:
    """" εξαμήνου" and the like; nothing for a quarter, the usual case."""
    months = 6 if figure.get("period") == "half" else figure.get("months")
    return {6: " εξαμήνου", 9: " εννεαμήνου", 12: " έτους"}.get(months, "")


def _pace(growth: float, previous: float, period: str) -> str:
    gap = growth - previous
    said = percent(previous) if abs(previous) < BIG_PCT else f"περισσότερο από {percent(BIG_PCT)}"
    if _sign(growth, FLAT_PCT) * _sign(previous, FLAT_PCT) == -1:
        head = "Από πτώση σε ανάπτυξη" if growth > 0 else "Από ανάπτυξη σε πτώση"
    elif abs(gap) < pr.ACCEL_PP:
        return f"Περίπου ίδιος ρυθμός με το προηγούμενο {period} ({said})."
    elif growth >= 0 and previous >= 0:
        head = "Η ανάπτυξη " + ("επιταχύνεται" if gap > 0 else "επιβραδύνεται")
    elif growth < 0 and previous < 0:
        head = "Η πτώση " + ("μικραίνει" if gap > 0 else "μεγαλώνει")
    else:  # one of the two is next to zero: neither a growth nor a fall to speak of
        head = f"{'Καλύτερος' if gap > 0 else 'Χειρότερος'} ρυθμός"
    return f"{head}: {percent(growth)} από {said} το προηγούμενο {period}."


def _profit(figure: dict[str, Any], currency: str | None) -> str:
    current, prior, amounts = figure["current"], figure["prior"], figure.get("anchored") is not False
    now, before = (money(v, currency) for v in (current, prior))
    period, way = period_words(figure), direction(figure)
    if current < 0 <= prior:
        return f"Γύρισε σε ζημιά{period} {now}, από κέρδη {before} πέρυσι." if amounts else f"Γύρισε σε ζημιά{period}."
    if prior < 0 <= current:
        return f"Γύρισε σε κέρδη{period} {now}, από ζημιά {before} πέρυσι." if amounts else f"Γύρισε σε κέρδη{period}."
    if current < 0:
        if not way:
            return f"Ζημιά{period} {now}, περίπου όση και πέρυσι ({before})." if amounts else \
                f"Ζημιά{period}, όπως και πέρυσι."
        word = "μικρότερη" if way > 0 else "μεγαλύτερη"
        return f"Ζημιά{period} {now}, {word} από πέρυσι ({before})." if amounts else f"Ζημιά{period}, {word} από πέρυσι."
    change = _change(figure)
    if prr.coarse(figure) or way is None:  # "3 million" may be 2.55 or 3.45: no percentage
        return f"Κέρδη{period} {now}, από {before} πέρυσι." if amounts else f"Κέρδη{period}, όπως και πέρυσι."
    if not amounts:
        return f"Κέρδη{period} {percent(change)} από πέρυσι." if abs(change) < BIG_PCT else \
            f"Κέρδη{period} πολλαπλάσια από πέρυσι."
    return f"Κέρδη{period} {now}, " + (f"από {before} πέρυσι." if abs(change) >= BIG_PCT else f"{percent(change)}.")


def _per_share(figure: dict[str, Any]) -> str:
    current, prior = figure["current"], figure["prior"]
    decimals = 2 if number(current, 2) != number(prior, 2) else 3
    return (f"{'Κέρδη' if min(current, prior) >= 0 else 'Αποτέλεσμα'} ανά μετοχή{period_words(figure)} "
            f"{number(current, decimals)} από {number(prior, decimals)}.")


def _margin(revenue: dict[str, Any], income: dict[str, Any]) -> tuple[float, str] | None:
    """(points moved, sentence); ``None`` when the two figures do not belong together or say too little."""
    if any(f.get("anchored") is False for f in (revenue, income)) or prr.coarse(income) \
            or any(revenue.get(k) != income.get(k) for k in ("prior_end", "period")) \
            or min(revenue["current"], revenue["prior"]) <= 0:
        return None
    now, before = (income[k] / revenue[k] * 100 for k in ("current", "prior"))
    if max(abs(now), abs(before)) > 100:  # a company almost without revenue has no margin to speak of
        return None
    moved = now - before
    if number(now, 1) == number(before, 1):
        return moved, f"Το καθαρό περιθώριο έμεινε στο {number(now, 1)}%."
    head = f"Το καθαρό περιθώριο {'ανέβηκε' if moved > 0 else 'έπεσε'} από {number(before, 1)}% σε {number(now, 1)}%"
    if _sign(moved, pr.MARGIN_PP):
        return moved, head + f": {'καλύτερο' if moved > 0 else 'χειρότερο'} κατά {number(abs(moved), 1)} μονάδες."
    steady = ": σταθερό" if abs(_change(income)) < ONE_OFF_PCT else ""  # 3.2% to 1.2% is most of a thin profit
    return moved, head + f", αλλαγή μικρότερη από 2 μονάδες{steady}."


def _one_off(revenue: dict[str, Any], income: dict[str, Any], moved: float | None) -> bool:
    """Profit far from revenue. A loss that grows or shrinks is no sign of a one-off amount."""
    if income["current"] < 0 and income["prior"] < 0:
        return False
    if moved is not None and abs(moved) >= ONE_OFF_POINTS and min(income["current"], income["prior"]) > 0:
        return True
    ways = direction(revenue), direction(income)
    return (not prr.coarse(income) and all(ways) and ways[0] != ways[1] and abs(_change(income)) >= ONE_OFF_PCT
            and period_words(revenue) == period_words(income))


def explain(numbers: dict[str, Any], previous: float | None = None, currency: str | None = None) -> dict[str, Any]:
    """{"sentences": [...], "signs": {"revenue" / "profit" / "margin": 1, 0, -1 or None}}. ``previous`` is the revenue
    growth of the period before, ``currency`` the unit of the company's SEC figures; without it the amounts are said to
    be in an unknown currency."""
    known = {n: f for n, f in numbers.items() if f.get("check") != "differs" and f.get("prior")}
    revenue, income, eps = (known.get(n) for n in ("revenue", "net_income", "eps_diluted"))
    sentences: list[str] = []
    signs: dict[str, int | None] = {"revenue": None, "profit": None, "margin": None}
    if revenue:
        growth, signs["revenue"] = _change(revenue), direction(revenue)
        amounts = revenue.get("anchored") is not False
        head = f"Έσοδα{period_words(revenue)}" + (f" {money(revenue['current'], currency)}," if amounts else "")
        if signs["revenue"] is None:
            sentences.append(f"{head} περίπου όσα και πέρυσι.")
        else:
            sentences.append(f"{head} {percent(growth)} από πέρυσι.")
            if previous is not None:
                sentences.append(_pace(growth, previous, "εξάμηνο" if revenue.get("period") == "half" else "τρίμηνο"))
    profit = ([_profit(income, currency)] if income else []) + ([_per_share(eps)] if eps else [])
    if profit:
        sentences.append(" ".join(profit))
        signs["profit"] = direction(income or eps)
    if revenue and income:
        margin = _margin(revenue, income)
        if margin:
            signs["margin"] = _sign(margin[0], pr.MARGIN_PP)
            sentences.append(margin[1])
        if _one_off(revenue, income, margin[0] if margin else None):
            what = "Τα κέρδη κινήθηκαν" if min(income["current"], income["prior"]) >= 0 else "Το αποτέλεσμα κινήθηκε"
            sentences.append(f"{what} πολύ διαφορετικά από τα έσοδα: πιθανό έκτακτο ποσό, δες το δελτίο.")
    if currency is None and any(f.get("anchored") is not False for f in (revenue, income) if f):
        sentences.append("Το νόμισμα των ποσών είναι άγνωστο.")
    foreign = [f for f in known.values() if f.get("anchored") is False]
    if foreign:
        sentences.append("Τα στοιχεία είναι από το δελτίο της εταιρείας, χωρίς επιβεβαίωση από την SEC."
                         + (" Δεν φαίνεται ποια περίοδο αφορούν." if any(not f.get("months") for f in foreign) else ""))
    unknown = [word for name, word in NAMES.items() if name not in known]
    if unknown:
        sentences.append(f"Άγνωστα: {', '.join(unknown)}.")
    return {"sentences": sentences, "signs": signs}


def view(signs: dict[str, int | None], direction: str | None) -> str:
    """Whether the figures go with a position: "with", "against", "mixed" or "unknown". A description, never a signal."""
    known = [s for s in signs.values() if s is not None]
    if len(known) < 2 or direction not in ("long", "short"):
        return "unknown"
    ways = {s for s in known if s}
    if len(ways) != 1:
        return "mixed"
    return "with" if (ways == {1}) == (direction == "long") else "against"
