"""Press-release reader: the company's own results the day it announces them (8-K item 2.02, exhibit 99.1).

Owner's decision 2026-10-22: take the financial results from the company itself, as soon as they are out. The
10-Q with XBRL follows days or weeks later; the press release is filed with the SEC the same hour as the
announcement. Every night, for every listed company (``research_universe.py``) with a new 8-K - or 6-K, the
foreign filers' current report (owner 2026-10-22, the LAES case) - in the SEC daily index:

1. the filing's index page gives its items and documents; only 8-Ks with item 2.02 (results of operations) and an
   EX-99 exhibit go on (EX-99.1 first; many companies name it EX-99, EX-99.01 or EX-99.A);
2. the exhibit's tables are read deterministically (no LLM): total revenue, net income (loss) and diluted EPS of
   the new quarter. Press releases lay their columns out in many ways (current year first, prior year first, or a
   row of quarters like Netflix's letter), so a figure is accepted only when it is anchored: one cell of the row
   must equal, within 0.5% and at some scale, the same quarter a year earlier that the SEC already held before the
   release (companyfacts), and the column of the new quarter must be proven: beside the prior year, or with only
   quarters the SEC already held between them. No anchor or no proof, no figure: unknown, never a guess;
   A foreign filer reporting only once a year in XBRL (LAES) has no prior-year half or quarter to anchor on: its 6-K
   tables are read only when the header itself names the same period in two consecutive years, the same
   plausibility bounds apply, and the figures are marked ``anchored: false`` (tag ``pr_verified = no``);
3. when the 10-Q or 10-K arrives each anchored figure is compared with it (``check``: confirmed, differs, pending);
   a figure that differs gives no tag, and ``accuracy`` says how many were right;
4. the event joins the results journal (``earnings_journal.py``) with the filing day as the announcement day and
   tags ``pr_revenue_growth``, ``pr_profit`` and ``pr_eps``: the journal's tests pick them up by themselves.

Reader version 2 (owner 2026-12-23, docs/superpowers/specs/2026-12-23-results-reading-design.md): version 1 took the
new quarter for the "previous" one whenever the 10-Q was already in, so it rejected the right cell or read the previous
quarter (182 of 881 compared readings wrong). Its rows are read once more, newest first, with what the night's page
limit leaves; the first reading stays in ``previous_json``.

Every number is taken from the exhibit's own text and stored with the table row it came from. These are
"press release" figures, not audited; the 10-Q confirms them later. At most ``MAX_FILINGS`` SEC pages per night
under the shared SEC rate limit; a backlog drains over the following nights.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import gzip
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Callable
import zlib

ROOT = Path(__file__).resolve().parent
MAX_FILINGS = 400
LOOKBACK_DAYS = 10
TOLERANCE = 0.005
AGREE = 0.02  # two tables of one release print the same figure at different rounding
COARSE = 0.02  # a figure whose printed rounding may hide more than this says little: "3" million for 2.55 or 3.45
READER_VERSION = 2
NEWS_DAYS = 10           # a period reported longer than this before the release is not its news
PRIOR_DAYS = (360, 480)  # how long before the release the same quarter of the year before may have ended
FAILURES_IN_A_ROW = 5    # pages that did not open one after the other: the re-reading stops for the night
EXHIBITS_OPENED = 2      # of one 8-K: the second only when the first gives no figure
REVENUE = re.compile(r"^(total\s+)?(net\s+)?(revenues?|sales|net sales|total net sales)(\s*,\s*net)?\s*$", re.I)
NET_INCOME = re.compile(r"^net\s+(income|loss|income\s*\(loss\)|\(loss\)\s*income|earnings)"
                        r"(\s+attributable to (?!(the )?(redeemable )?(non-?\s?controlling|minority))[\w\s.,&'-]+)?\s*$", re.I)
LOSS = re.compile(r"^net\s+loss\b", re.I)  # a row that can only hold losses, with or without brackets
EPS_DILUTED = re.compile(r"^(diluted|diluted (net )?(income|earnings|loss)( \(loss\))? per (common )?share"
                         r"|(net )?(income|earnings)( \(loss\))? per share[ -]+diluted|diluted eps)\s*:?\s*$", re.I)
# Earnings without what the company leaves out. A reconciliation, or a road to EBITDA, starts from the reported figure.
ADJUSTED = re.compile(r"\bnon[-\u2013]?\s?(?:GAAP|IFRS)\b|\badjusted\b(?! for\b)|\bpro[\s-]?forma\b|\bnormali[sz]ed\b"
                      r"|\bexcluding (?:special|certain|one|unusual|non)|\bbefore special items\b"
                      r"|\b(?:core|underlying|comparable|ongoing|headline|cash) (?:earnings|net|income|results|profit|EPS)\b", re.I)
REPORTED = re.compile(r"\breported\b|(?<!non)(?<!non.)\b(?:GAAP|IFRS)\b", re.I)
RECONCILED = re.compile(r"reconcil|EBITDA", re.I)
YEAR = re.compile(r"\b(20\d\d)\b")
QUARTER_TOKEN = re.compile(r"\bQ[1-4]\b|\b[1-4]Q\b", re.I)
QUARTER_YEAR = re.compile(r"(?:\bQ[1-4]|\b[1-4]Q)\W{0,3}(?:FY\W?)?(20\d\d|\d\d)\b|\b(20\d\d)\W{0,3}(?:Q[1-4]|[1-4]Q)\b", re.I)
NUMBER = re.compile(r"^\(?-?\(?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)\)?$")
CURRENCY = re.compile(r"^(?:(?:US|C|CA|A|HK|NT|R)?\$|USD|RMB|CNY|EUR|GBP|CAD|CHF|JPY|[€£¥])\s*", re.I)
FOOTNOTE = re.compile(r"(?<=[\d)])\s*(?:\(\w{1,2}\)|[*†‡]+)+$")
RELATIVE = re.compile(r"%|\b(?:bps|bp|pts|pp|points)\b", re.I)
CHANGE = re.compile(r"change|variance|growth|increase|decrease|\by/y\b|\bq/q\b|\byoy\b|\bqoq\b|\bvs\b", re.I)
DOLLARS = re.compile(r"US\s?\$|\bUSD\b", re.I)
OTHER_CURRENCY = re.compile(r"\b(?:RMB|CNY|EUR|GBP|CAD|CHF|JPY|HKD|TWD|KRW|INR|AUD|SGD|BRL|MXN|ILS|NIS|SEK|NOK|DKK|ZAR)\b"
                            r"|\b(?:HK|NT|CA?|A|S|R|MX)\$|[€£¥₩₪₹]", re.I)
TO_DATE = re.compile(r"\bYTD\b|\byear[\s-]to[\s-]date\b|\bcumulative\b", re.I)
MONTHS = {3: re.compile(r"\b(?:three|3)[\s-]*(?:(?:and|&|,)\s*(?:six|nine|twelve|6|9|12)[\s-]*)?months?\b|\b3M\b|\bquarter\b|\bQ[1-4]\b|\b[1-4]Q\b", re.I),
          6: re.compile(r"\b(?:six|6)[\s-]*months?\b|\b6M\b|\bhalf\b|\bH[12]\b|\b[12]H\b", re.I),
          9: re.compile(r"\b(?:nine|9)[\s-]*months?\b|\b9M\b", re.I),
          12: re.compile(r"\b(?:twelve|12)[\s-]*months?\b|\b12M\b|\byears? ended\b|\bfull[\s-]year\b|\bfiscal year\b|\bFY", re.I)}
ORDINAL = re.compile(r"\b(first|second|third|fourth)\b", re.I)
EXHIBIT = re.compile(r"^EX-99(?:\.(\w+))?\b", re.I)
MONTH = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", re.I)
LABEL = re.compile(r"^\(|\b(?:in|of) (?:millions|thousands)\b|\bexcept\b|\bunaudited\b", re.I)
UNNAMED = 99  # months of a table whose header names no period
NOTE = re.compile(r"^notes?\.?$", re.I)
INVISIBLE = str.maketrans({"\u200b": None, "\u200c": None, "\u200d": None, "\ufeff": None, "\u2060": None,
                           "\u2212": "-", "\u2010": "-", "\u2011": "-"})  # zero-width characters; the minus sign
EPS_CONCEPTS = ("EarningsPerShareDiluted", "DilutedEarningsLossPerShare")
INCOME_CONCEPTS = ("NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic",
                   "ProfitLossAttributableToOwnersOfParent")

# The same quarter (or half) a year earlier: {"prior", "prior_end", "period", "between", "older"}; ``between`` are the
# quarters after it that the SEC held before the release, ``older`` those before it.
Anchor = dict[str, Any]

Fetch = Callable[[str], str]
Anchors = Callable[[str, date], dict[str, dict[str, Any]]]


def to_number(cell: str) -> float | None:
    text = cell.replace("—", "").replace("–", "").replace("$", "").replace("\xa0", " ").replace(" ", "")
    if not text or text == "-":
        return None
    match = NUMBER.match(text)
    if not match:
        return None
    value = float(match.group(1).replace(",", ""))
    return -value if text.startswith("(") or text.startswith("-") else value


def row_figures(row: list[str]) -> list[tuple[float, float] | None]:
    """(value, printed step) of each column after the label. A dash, "N/A" or any other word keeps its place as
    ``None``: its neighbour must never slide into the column of the new quarter. Percentages and bare currency signs
    are no columns of figures; a footnote mark after a number is dropped."""
    out: list[tuple[float, float] | None] = []
    for cell in row[1:]:
        text = CURRENCY.sub("", cell.translate(INVISIBLE).replace("\xa0", " ").strip()).strip()
        if not text or RELATIVE.search(text):
            continue
        text = FOOTNOTE.sub("", text)
        value = to_number(text)
        decimals = re.search(r"\.(\d+)", text)
        out.append(None if value is None else (value, 10.0 ** -len(decimals.group(1)) if decimals else 1.0))
    return out


def row_values(row: list[str]) -> list[float | None]:
    return [None if f is None else f[0] for f in row_figures(row)]


def table_rows(table: Any) -> list[list[str]]:
    rows = []
    for tr in table.find_all("tr"):
        merged: list[str] = []
        for cell in (td.get_text(" ", strip=True).translate(INVISIBLE).strip() for td in tr.find_all(["td", "th"])):
            if merged and cell in (")", "%", ")%", "%)"):  # "$" and ")" are often cells of their own
                merged[-1] += cell
            elif cell not in ("$", ""):
                merged.append(cell)
        if merged:
            rows.append(merged)
    return rows


def title(table: Any) -> str:
    """The short line printed just above a table: many name it there and not inside."""
    for text in table.find_all_previous(string=True, limit=12):
        words = " ".join(text.translate(INVISIBLE).split())
        if text.find_parent("table") is not None:
            return ""
        if len(words) > 3 and (ADJUSTED.search(words) or not LABEL.search(words)):
            return words if len(words) <= 120 and not words.endswith(".") else ""  # a sentence is no title
    return ""


def _adjusted_columns(row: list[str]) -> bool:
    """Whether a row without figures names adjusted columns. A row of percentages names none, and "2025 As Adjusted"
    beside a plain 2026 is last year restated: the newest year decides."""
    years = [(int(YEAR.findall(c)[-1]), bool(ADJUSTED.search(c))) for c in row if YEAR.search(c)]
    if years:
        return (max(years)[0], True) in years or (not YEAR.search(row[0]) and bool(ADJUSTED.search(row[0])))
    return any(ADJUSTED.search(c) for c in row[1:])


def adjusted(rows: list[list[str]], i: int, above: str) -> bool:
    """Whether row ``i`` holds adjusted earnings by its own name, its columns' names, the heading of its section or the
    title of its table. Such a figure is not the one reported to the SEC: it is left unknown, never compared with it."""
    if ADJUSTED.search(rows[i][0]):
        return True
    texts = [row for row in rows[:i] if not any(f is not None for f in row_figures(row)) or len(year_cells([row])[0]) >= 2]
    headings = [row[0] for row in texts if len(row) == 1 and (ADJUSTED.search(row[0]) or not LABEL.search(row[0]))]
    if any(_adjusted_columns(row) for row in texts if len(row) > 1):
        return True
    if headings and REPORTED.search(headings[-1]) and not ADJUSTED.search(headings[-1]):
        return False
    names = [above, *headings[:1], *headings[-1:]]
    return any(ADJUSTED.search(name) and not RECONCILED.search(name) for name in names)


def layout(rows: list[list[str]]) -> str:
    header = " ".join(" ".join(r) for r in rows[:4])
    if len(QUARTER_TOKEN.findall(header)) >= 3 and quarter_columns(rows):  # in columns, not only in a title
        return "quarter_row"
    years = [int(y) for y in YEAR.findall(header)]
    return "prior_first" if len(years) >= 2 and years[0] < years[1] else "current_first"


def _same(a: float, b: float | None, eps: bool) -> bool:
    return b is not None and abs(a - b) <= TOLERANCE * abs(b) + (0.005 if eps else 0.0)


def quarter_columns(rows: list[list[str]], figures: int | None = None) -> list[tuple[int, int | None] | None]:
    """(quarter, year) of each column of a row of quarters; ``None`` for a column that is something else (a full year,
    year to date). The year is ``None`` when the header prints it in another row. Empty when no row names them. When a
    row has fewer ``figures`` the columns of changes are left out: a change printed in percent is no figure."""
    for row in rows[:6]:
        cells = row if QUARTER_TOKEN.search(row[0]) or YEAR.search(row[0]) or MONTHS[12].search(row[0]) else row[1:]
        out: list[tuple[int, int | None] | None] = []
        for cell in cells:
            token = QUARTER_TOKEN.findall(cell)
            year = QUARTER_YEAR.search(cell)
            digits = next((g for g in year.groups() if g), None) if year else None
            out.append(None if len(token) != 1 or CHANGE.search(cell) or TO_DATE.search(cell) else
                       (int(re.sub(r"\D", "", token[0])), int(digits[-2:]) if digits else None))
        if sum(c is not None or bool(TO_DATE.search(cell)) for c, cell in zip(out, cells)) >= 3:
            return out if figures in (None, len(out)) else [c for c, cell in zip(out, cells) if not CHANGE.search(cell)]
    return []


def anchored(values: list[float | None], anchor: Anchor, kind: str, eps: bool,
             quarters: list[tuple[int, int | None] | None] | None = None) -> tuple[float, float, int, int] | None:
    """(current, scale, prior column, current column) when one cell equals the known prior-year quarter and the column
    of the new quarter is proven: by the header of a row of quarters (the same quarter, the next year), or because the
    cells between the two are quarters the SEC already held. A cell equal to such a quarter (a "previous quarter"
    column, as in Intuitive Surgical's release) is never taken for the new one."""
    prior = anchor["prior"]
    if not prior:
        return None

    def new_column(j: int, known: list[bool]) -> int | None:
        if kind == "prior_first":
            return 1 if j == 0 else None
        if kind != "quarter_row":  # newest first; year-to-date columns sit to the right and are never looked at
            return 0 if j == 1 or (j >= 2 and all(known[1:j])) or (j == 4 and sum(known[1:4]) >= 2) else None
        if not quarters or len(values) != len(quarters) or quarters[j] is None:
            return None  # an empty cell would shift the others
        quarter, year = quarters[j]
        hits = []
        for k, column in enumerate(quarters):
            if k == j or column is None or column[0] != quarter:
                continue
            if year is not None and column[1] is not None:
                if column[1] == year + 1:
                    hits.append(k)
            elif (k == j + 4 and sum(known[j + 1:k]) >= 2) or (k == 0 and j == 4 and sum(known[1:4]) >= 2):
                hits.append(k)
        return hits[0] if len(hits) == 1 else None  # two: a segment beside the total, adjusted beside GAAP

    for factor in ((1.0,) if eps else (1.0, 1e3, 1e6, 1e9)):
        def held(value: float | None, quarters_held: list[float], factor: float = factor) -> bool:
            return value is not None and any(_same(value * factor, q, eps) for q in quarters_held)

        for j, value in enumerate(values):
            if value is None or not _same(value * factor, prior, eps):
                continue
            known = [held(v, anchor["between"]) for v in values]
            k = new_column(j, known)
            current = values[k] if k is not None and k < len(values) else None
            # beside the prior year the place is proof enough: figures do repeat (22 right ones lost for 2 wrong)
            older = (j != 1 or kind == "quarter_row") and held(current, anchor["older"])
            if current is not None and not known[k] and not older:
                return current * factor, factor, j, k
    return None


# How far a new quarter may sit from the same quarter a year earlier before the cell is taken for another column
# (year to date, a segment, a per-share figure): revenue rarely falls by two thirds or triples in a year (LAES grew
# 131% in H1 2026, so the bound is wider than doubling); diluted EPS is checked
# only when last year's was not near zero; net income may swing up to tenfold either way.
BOUNDS = {"revenue": (0.33, 3.0), "eps_diluted": (0.2, 5.0), "net_income": (0.1, 10.0)}


def plausible(name: str, current: float, prior: float) -> bool:
    if current == prior:
        return False  # the prior-year cell itself, repeated in another column
    if name == "eps_diluted" and abs(prior) < 0.05:
        return True
    low, high = BOUNDS[name]
    return low <= abs(current) / abs(prior) <= high


def year_cells(header: list[list[str]]) -> tuple[list[str], int]:
    """The first header row that names a year per column, and how many columns of the table are something else (a
    change, a translation into US dollars)."""
    cells = next((c for c in ([c for c in row if len(YEAR.findall(c)) == 1 and not CHANGE.search(c)] for row in header)
                  if len(c) >= 2), [])
    return cells, max(map(_other_columns, header), default=0)


def _other_columns(row: list[str]) -> int:
    """The changes and translations of one header row that stand after two columns of figures. One between the two years
    is not counted: were it a figure, the second would not be last year's."""
    # "US$" over every column is the unit; beside another currency, or a year without it, a translation
    translated = any(not DOLLARS.search(c) and (OTHER_CURRENCY.search(c) or YEAR.search(c)) for c in row[1:])
    other = [bool(CHANGE.search(c)) or c == "%" or bool(translated and DOLLARS.search(c) and not YEAR.search(c)) for c in row]
    plain = [k for k, c in enumerate(row) if not other[k] and not (k == 0 and LABEL.search(c))]
    for kind in (YEAR, OTHER_CURRENCY):
        named = [k for k in plain if kind.search(row[k])]
        if len(named) >= 2:
            plain = named
            break
    return sum(is_other and (len(plain) < 2 or plain[1] < k) for k, is_other in enumerate(other))


def one_column_a_year(header: list[list[str]], values: list[Any], others: int | None = None) -> bool:
    """Whether the row has one figure for each year of the header (reported beside adjusted would make two)."""
    cells, most = year_cells(header)
    return len(cells) <= len(values) <= len(cells) + (most if others is None else others)


def coarse(figure: dict[str, Any]) -> bool:
    return figure.get("step", 0.0) / 2 > COARSE * abs(figure["current"])


def agree(a: float, step_a: float, b: float, step_b: float) -> bool:
    return abs(a - b) <= max(AGREE * abs(b), (step_a + step_b) / 2 * 1.001)


def read_tables(html: str, anchors: dict[str, Anchor]) -> dict[str, Any]:
    """Revenue, net income and diluted EPS of the new quarter, each anchored on the prior-year quarter the SEC
    held before the release (``anchors_from``). Without an anchor nothing is read. Of two tables that agree the finer
    figure is kept ("$3.0 billion" beside 3,048.7)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    found: dict[str, Any] = {}
    disagree: set[str] = set()
    for table in soup.find_all("table"):
        rows = table_rows(table)
        if len(rows) < 3:
            continue
        kind, above = layout(rows), title(table)
        for i, row in enumerate(rows):
            label, figures = row[0], row_figures(row)
            if len(figures) < 2:
                continue
            values = [None if f is None else f[0] for f in figures]
            for name, pattern in (("revenue", REVENUE), ("net_income", NET_INCOME), ("eps_diluted", EPS_DILUTED)):
                anchor = anchors.get(name)
                if anchor is None or not pattern.match(label) or (name != "revenue" and adjusted(rows, i, above)):
                    continue
                header = rows[:min(i, 6)]
                if kind == "prior_first" and not one_column_a_year(header, values):
                    continue
                if len(year_cells(header)[0]) >= 2 and len(set(YEAR.findall(" ".join(map(" ".join, header))))) == 1:
                    continue  # every column belongs to one year: nothing here is a year apart
                prior = anchor["prior"]
                hit = anchored(values, anchor, kind, name == "eps_diluted", quarter_columns(rows, len(values)))
                if hit is None or not plausible(name, hit[0], prior):
                    continue  # another column (year to date, a segment, per share): unknown, not wrong
                current, factor, j, k = hit
                step = figures[k][1] * factor
                if name in found:
                    # the whole company and a part of it, or two definitions: the page does not say which is ours
                    if not agree(current, step, found[name]["current"], found[name]["step"]):
                        disagree.add(name)
                    if step >= found[name]["step"]:
                        continue
                found[name] = {"current": current, "prior": prior, "row": " | ".join(row)[:300], "step": step,
                               "scale": factor, "layout": kind, "prior_column": j, "current_column": k,
                               "prior_end": anchor["prior_end"], "period": anchor["period"], "check": "pending"}
    for name in disagree:
        found.pop(name)
    if found.get("revenue") and (found["revenue"]["current"] <= 0 or coarse(found["revenue"])):
        found.pop("revenue")  # its growth is what counts; of net income the sign is, so a coarse one stays
    income, eps = found.get("net_income"), found.get("eps_diluted")
    if income and eps and (income["current"] - income["prior"]) * (eps["current"] - eps["prior"]) < 0 \
            and abs(income["current"] / income["prior"] - 1) > 0.05:
        found.pop("eps_diluted")  # earnings and earnings per share moving opposite ways: one cell is wrong
    return found


def durations(text: str) -> list[int]:
    """The lengths in months a header names, in the order it names them."""
    return [m for _, m in sorted((match.start(), months) for months, pattern in MONTHS.items()
                                 for match in pattern.finditer(text))]


def header_order(header: list[list[str]]) -> str | None:
    """"current_first" or "prior_first" when the first two period cells of the header name the same period in two
    consecutive years; otherwise None (two quarters side by side, a quarter against a year end, a row of quarters)."""
    cells, _ = year_cells(header)
    if not cells:
        return None
    first, second = (int(YEAR.findall(c)[0]) for c in cells[:2])
    named = [" ".join(re.findall(r"[a-z]+|\d+", YEAR.sub(" ", c).lower())) for c in cells[:2]]
    if abs(first - second) != 1 or named[0] != named[1]:
        return None
    text = " ".join(" ".join(r) for r in header)
    lengths = len(set(durations(text)))
    if lengths >= 2 and len(cells) < 2 * lengths:
        return None  # "three months | year" over two years: one column of each
    if not named[0] and (len({m.lower()[:3] for m in MONTH.findall(text)}) > 1 or len(QUARTER_TOKEN.findall(text)) >= 2
                         or len({o.lower() for o in ORDINAL.findall(text)}) > 1):
        return None  # bare years: the period stands in another row, one and the same for every column
    return "current_first" if first > second else "prior_first"


def _same_growth(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two tables of a 6-K print the same figures, in whatever unit: the growth agrees within the printed rounding."""
    ratios = [f["current"] / f["prior"] for f in (a, b)]
    rounding = sum(f["step"] / 2 / abs(f[k]) for f in (a, b) for k in ("current", "prior"))
    return a["current"] * b["current"] >= 0 and abs(ratios[0] - ratios[1]) <= (AGREE + rounding) * abs(ratios[1])


def read_unanchored(html: str) -> dict[str, Any]:
    """Revenue and net income of a 6-K whose company has no interim XBRL to anchor on: the first two columns, only when
    the header proves them to be the same period one year apart (``header_order``), plausibility bounds, marked
    unverified. Scale-free: only the growth and the sign matter for the tags. The shortest period of the release
    counts, and its tables must agree with each other and with those that name no period (a segment beside the whole:
    unknown)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    seen: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for table in soup.find_all("table"):
        rows = table_rows(table)
        if len(rows) < 3:
            continue
        above = title(table)
        for i, row in enumerate(rows):
            name = next((n for n, p in (("revenue", REVENUE), ("net_income", NET_INCOME)) if p.match(row[0])), None)
            if name is None or (name != "revenue" and adjusted(rows, i, above)):
                continue
            header = rows[:min(i, 6)]
            order, figures = header_order(header), row_figures(row)
            if order is None:
                continue
            periods, others = year_cells(header)
            others = max(0, others - sum(bool(RELATIVE.search(c)) for c in row[1:]))  # the changes printed in money
            if any(NOTE.match(c) for r in header for c in r) and (figures[0] is None or 0 < figures[0][0] < 100):
                if len(figures) == len(periods) + others + 1 and (figures[0] is None or figures[0][1] == 1.0):
                    figures = figures[1:]  # the number of the note, not a figure
                elif len(figures) > len(periods):
                    continue  # a note without its change, or a figure whose note is empty
            if not one_column_a_year(header, figures, others) or figures[0] is None or figures[1] is None:
                continue
            (current, step), (prior, _) = figures[:2] if order == "current_first" else (figures[1], figures[0])
            if LOSS.match(row[0]):  # printed without brackets it is still a loss; one of each is not known
                if current * prior < 0:
                    continue
                current, prior = -abs(current), -abs(prior)
            if not prior or not plausible(name, current, prior) or (name == "revenue" and min(current, prior) <= 0):
                continue
            months = durations(periods[0]) or durations(" ".join(" ".join(r) for r in header)) or [UNNAMED]
            seen.setdefault(name, []).append((months[0], {
                "current": current, "prior": prior, "row": " | ".join(row)[:300], "scale": None, "step": step,
                "layout": order, "anchored": False, "months": None if months[0] == UNNAMED else months[0]}))
    found = {}
    for name, figures_seen in seen.items():
        shortest = min(m for m, _ in figures_seen)
        same = [f for m, f in figures_seen if m in (shortest, UNNAMED)]
        if all(_same_growth(f, same[0]) for f in same):
            found[name] = min(same, key=lambda f: f["step"] / abs(f["current"]))  # the finest printing
    if found.get("revenue") and coarse(found["revenue"]):
        found.pop("revenue")
    return found


def _eps_quarters(raw: dict[str, Any], as_of: date) -> dict[date, float]:
    import periodic_results as pr

    out: dict[date, float] = {}
    for concept in EPS_CONCEPTS:
        units = (((raw.get("facts") or {}).get("us-gaap") or {}).get(concept) or {}).get("units", {})
        for row in units.get("USD/shares", []):
            start, end, filed = (pr._day(row.get(k)) for k in ("start", "end", "filed"))
            if start and end and filed and filed <= as_of and isinstance(row.get("val"), (int, float)) \
                    and pr._kind(start, end) == "quarter":
                out[end] = float(row["val"])
    return out


def latest_reported(raw: dict[str, Any], as_of: date) -> date | None:
    """The end of the latest period the SEC held on a day, from revenue, net income or diluted EPS, of any length."""
    import periodic_results as pr

    ends = []
    for concept in (*pr.FLOWS["revenue"], *pr.FLOWS["net_income"], *EPS_CONCEPTS):
        for taxonomy in ("us-gaap", "ifrs-full"):
            units = (((raw.get("facts") or {}).get(taxonomy) or {}).get(concept) or {}).get("units", {})
            for row in (r for rows in units.values() for r in rows or []):
                start, end, filed = (pr._day(row.get(k)) for k in ("start", "end", "filed"))
                if start and end and filed and end <= filed <= as_of and pr._kind(start, end):
                    ends.append(end)  # not a mistyped year in the future
    return max(ends, default=None)


def anchors_from(raw: dict[str, Any], filed: date) -> dict[str, Anchor]:
    """The same quarter a year earlier as the SEC held it the day before the release, for revenue, net income and
    diluted EPS, each on its own: a quarter where the company has one, else a half-year. Facts filed with the release or
    after it are left out: a 10-Q filed the same day already holds the new quarter.

    The quarter announced is the one that follows the latest period reported ``NEWS_DAYS`` before the release: a late
    annual release (end of March) is not about the first quarter, and a January release without last year's fourth
    quarter is not about the third. No quarter that fits, no anchor."""
    import periodic_results as pr

    before = filed - timedelta(days=1)
    reported = latest_reported(raw, filed - timedelta(days=NEWS_DAYS))
    if reported is None:
        return {}
    series = {name: pr.discrete(pr.concept_facts(raw, pr.FLOWS[name], before)) for name in ("revenue", "net_income")}
    series["eps_diluted"] = {"quarter": _eps_quarters(raw, before)}
    out: dict[str, Anchor] = {}
    for name, periods in series.items():
        for period, step in (("quarter", 120), ("half", 210)):
            values = periods.get(period) or {}
            ends = []
            for end in values:
                days, gap = (filed - end).days, (end + timedelta(days=365) - reported).days
                # the SEC store of some companies stops early (PPL, IDA): the quarter announced is then sure only
                # when the release comes too late to be anything newer and too early to be the one before
                if PRIOR_DAYS[0] <= days <= PRIOR_DAYS[1] and gap > 20 and (gap <= step or days >= 390):
                    ends.append(end)
            if ends:
                prior_end = max(ends)
                year_on = prior_end + timedelta(days=330)
                out[name] = {"prior": values[prior_end], "prior_end": str(prior_end), "period": period,
                             "between": [v for e, v in sorted(values.items()) if prior_end < e < year_on],
                             "older": [v for e, v in sorted(values.items()) if e < prior_end][-4:]}
                break
    return out


def confirm(raw: dict[str, Any], numbers: dict[str, Any]) -> dict[str, Any]:
    """Each anchored figure against the company's own XBRL of the same quarter, once it is in: ``confirmed``,
    ``differs`` or still ``pending``; within 0.5% or half a step of its own printing. A figure printed so coarsely that
    many values would fit is ``too_coarse``: it counts neither as right nor as wrong. Net income may be the figure with
    or without the minority interests. An answer once given stays: a later restatement is not a reading error."""
    import periodic_results as pr

    out: dict[str, Any] = {}
    for name, figure in numbers.items():
        prior_end = pr._day(figure.get("prior_end"))
        if prior_end is None or figure.get("check") in ("confirmed", "differs", "too_coarse"):
            out[name] = figure
            continue
        if name == "eps_diluted":
            series = [_eps_quarters(raw, date.max)]
        else:
            concepts = pr.FLOWS["revenue"] if name == "revenue" else INCOME_CONCEPTS
            series = [pr.discrete(pr.concept_facts(raw, (c,), date.max))[figure["period"]] for c in concepts]
        end = prior_end + timedelta(days=365)
        truth = [v for v in (pr._near_key(s, end) for s in series) if v is not None]
        rounding = figure.get("step", 0.0) / 2 * 1.001
        near = any(_same(figure["current"], v, name == "eps_diluted") or abs(figure["current"] - v) <= rounding for v in truth)
        check = "pending" if not truth else "differs" if not near else (
            "too_coarse" if name != "eps_diluted" and coarse(figure) else "confirmed")
        out[name] = {**figure, "check": check}
    return out


def press_tags(numbers: dict[str, Any]) -> dict[str, str | None]:
    numbers = {k: v for k, v in numbers.items() if v.get("check") != "differs"}  # the 10-Q said otherwise
    revenue, income, eps = (numbers.get(k) for k in ("revenue", "net_income", "eps_diluted"))
    growth = None if not revenue or not revenue["prior"] else (revenue["current"] / revenue["prior"] - 1) * 100
    if income is None:
        profit = None
    else:
        now, before = income["current"] >= 0, income["prior"] >= 0
        profit = ("profit" if now and before else "loss" if not now and not before else
                  "turned_profit" if now else "turned_loss")
    return {"pr_revenue_growth": None if growth is None else
            "<-10%" if growth < -10 else "-10..0%" if growth < 0 else "0..10%" if growth < 10 else
            "10..25%" if growth < 25 else ">=25%",
            "pr_profit": profit,
            "pr_eps": None if eps is None else "up" if eps["current"] > eps["prior"] else
            "down" if eps["current"] < eps["prior"] else "flat",
            "pr_verified": None if not numbers else
            "no" if any(v.get("anchored") is False for v in numbers.values()) else "yes"}


def read_index(html: str) -> dict[str, Any]:
    """Items and the EX-99 documents of an EDGAR filing index page, the likeliest press release first: EX-99.1, then the
    forms without a number (EX-99, EX-99.A, EX-99.PRESSRELEASE), then EX-99.2 and on."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    text = " ".join(t.get_text(" ", strip=True) for t in soup.select("div.formGrouping"))
    exhibits = []
    for tr in soup.select("table.tableFile tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        link = tr.find("a")
        match = EXHIBIT.match(cells[3]) if len(cells) >= 4 and link is not None else None
        if match is None or not str(link.get("href")).lower().endswith((".htm", ".html", ".txt")):
            continue
        number = (match.group(1) or "").lstrip("0")
        rank = (0, 0) if number == "1" else (2, int(number)) if number.isdigit() else (1, 0)
        # through the SEC's inline viewer ("/ix?doc=/Archives/...") only an empty page without the figures would open
        exhibits.append((rank, "https://www.sec.gov" + str(link.get("href")).removeprefix("/ix?doc=")))
    return {"items": sorted(set(re.findall(r"Item (\d\.\d\d)", text))),
            "exhibits": [url for _, url in sorted(exhibits, key=lambda e: e[0])]}


def schema(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS press_release (accession TEXT PRIMARY KEY, ticker TEXT NOT NULL,"
                 " cik TEXT NOT NULL, filed TEXT NOT NULL, items TEXT, exhibit_url TEXT, numbers_json TEXT,"
                 " status TEXT NOT NULL, recorded_at TEXT NOT NULL)")
    have = {r[1] for r in conn.execute("PRAGMA table_info(press_release)")}
    for column, kind in (("reader_version", "INTEGER"), ("previous_json", "TEXT"), ("reread_at", "TEXT"),
                         ("facts_mtime", "REAL"),  # the companyfacts file last compared with
                         ("tries", "INTEGER")):    # re-readings that failed: those rows wait behind the others
        if column not in have:
            conn.execute(f"ALTER TABLE press_release ADD COLUMN {column} {kind}")


def candidates(registry_db: Path, ciks: dict[str, str], since: date) -> list[tuple[str, str, str, str, str]]:
    """(accession, ticker, cik, filed, form) of the covered companies' 8-Ks and 6-Ks in the SEC daily index,
    newest first."""
    by_cik = {str(int(c)): t for t, c in ciks.items()}
    with closing(sqlite3.connect(f"file:{registry_db}?mode=ro", uri=True)) as conn:
        rows = conn.execute("SELECT accession, cik, filed_date, form FROM sec_filing_event"
                            " WHERE form IN ('8-K', '8-K/A', '6-K', '6-K/A') AND filed_date >= ?"
                            " ORDER BY filed_date DESC", (str(since),)).fetchall()
    return [(a, by_cik[str(int(c))], str(int(c)), f, form) for a, c, f, form in rows if str(int(c)) in by_cik]


def read_exhibits(urls: list[str], cik: str, filed: date, foreign: bool, fetch: Fetch, anchors: Anchors
                  ) -> tuple[dict[str, Any], str, int]:
    """(figures, the document they came from, pages opened). A 6-K carries no items and is mostly not results: only its
    first exhibit is opened."""
    known, pages = anchors(cik, filed), 0
    for url in urls[:1 if foreign else EXHIBITS_OPENED]:
        html = fetch(url)
        pages += 1
        numbers = read_tables(html, known) or (read_unanchored(html) if foreign else {})
        if numbers:
            return numbers, url, pages
    return {}, urls[0], pages


def _status(numbers: dict[str, Any], foreign: bool) -> str:
    return "read" if numbers else "no_results_table" if foreign else "no_anchored_figure"


def _folder(cik: str, accession: str) -> str:
    return (f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/{accession}-index.htm")


def _read_new(conn: sqlite3.Connection, items: list[tuple[str, ...]], fetch: Fetch, limit: int, anchors: Anchors
              ) -> tuple[list[dict[str, Any]], int]:
    schema(conn)
    known = {r[0] for r in conn.execute("SELECT accession FROM press_release")}
    stamp, used, done = datetime.now(timezone.utc).isoformat(), 0, []
    for item in items:
        accession, ticker, cik, filed = item[:4]
        foreign = len(item) > 4 and str(item[4]).startswith("6-K")
        if accession in known or used >= limit:
            continue
        try:
            index = read_index(fetch(_folder(cik, accession)))
            used += 1
        except Exception as exc:  # noqa: BLE001 - not readable tonight: tried again tomorrow
            print(f"[PRESS] {ticker} {accession} index unreadable: {type(exc).__name__}", flush=True)
            continue
        status, numbers, url = "not_results", {}, next(iter(index["exhibits"]), None)
        if ("2.02" in index["items"] or foreign) and url:  # a 6-K carries no items: its exhibit decides
            try:
                numbers, url, pages = read_exhibits(index["exhibits"], cik, date.fromisoformat(filed), foreign, fetch,
                                                    anchors)
                used += pages
            except Exception as exc:  # noqa: BLE001
                print(f"[PRESS] {ticker} exhibit unreadable: {type(exc).__name__}", flush=True)
                continue
            status = _status(numbers, foreign)
        elif "2.02" in index["items"]:
            status = "no_exhibit"
        conn.execute("INSERT INTO press_release (accession, ticker, cik, filed, items, exhibit_url, numbers_json, status,"
                     " recorded_at, reader_version) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (accession, ticker, cik, filed, ",".join(index["items"]), url, json.dumps(numbers), status, stamp,
                      READER_VERSION))
        conn.commit()
        if status == "read":
            done.append({"accession": accession, "ticker": ticker, "filed": filed, "numbers": numbers})
    return done, used


def update(conn: sqlite3.Connection, items: list[tuple[str, ...]], fetch: Fetch, limit: int = MAX_FILINGS,
           anchors: Anchors = lambda cik, filed: {}) -> list[dict[str, Any]]:
    return _read_new(conn, items, fetch, limit, anchors)[0]


def reread(conn: sqlite3.Connection, fetch: Fetch, limit: int, anchors: Anchors) -> int:
    """The results 8-Ks and the read 6-Ks of an earlier reader version, once more, newest first. The first reading is
    kept beside the new one; a page that does not open leaves its row as it was and goes to the end of the queue. The
    document already stored is opened, not a second one. Returns the pages opened: the last filing may take the night
    past the limit by up to two."""
    schema(conn)
    rows = conn.execute("SELECT accession, ticker, cik, filed, items, exhibit_url, numbers_json FROM press_release"
                        " WHERE COALESCE(reader_version, 1) < ? AND (status IN ('no_anchored_figure', 'no_exhibit')"
                        " OR status = 'read') ORDER BY COALESCE(tries, 0), filed DESC, accession", (READER_VERSION,)).fetchall()
    stamp, used, failed = datetime.now(timezone.utc).isoformat(), 0, 0
    for accession, ticker, cik, filed, items, url, numbers_json in rows:
        if used >= limit or failed >= FAILURES_IN_A_ROW:
            break
        foreign = "2.02" not in (items or "")
        try:
            urls = [url] if url else read_index(fetch(_folder(cik, accession)))["exhibits"]
            used += not url
            if urls:
                numbers, url, pages = read_exhibits(urls, cik, date.fromisoformat(filed), foreign, fetch, anchors)
                used += pages
            status = _status(numbers, foreign) if urls else "no_exhibit"
        except Exception as exc:  # noqa: BLE001 - the old row stays; tried again tomorrow
            print(f"[PRESS] {ticker} {accession} not read again: {type(exc).__name__}", flush=True)
            conn.execute("UPDATE press_release SET tries = COALESCE(tries, 0) + 1 WHERE accession=?", (accession,))
            conn.commit()
            failed += 1
            continue
        failed = 0
        conn.execute("UPDATE press_release SET exhibit_url=?, numbers_json=?, status=?,"
                     " previous_json=COALESCE(previous_json, ?), reread_at=?, reader_version=?, facts_mtime=NULL"
                     " WHERE accession=?",
                     (url, json.dumps(numbers if urls else {}), status, numbers_json, stamp, READER_VERSION, accession))
        conn.commit()
    return used


def night(conn: sqlite3.Connection, items: list[tuple[str, ...]], fetch: Fetch, limit: int, anchors: Anchors
          ) -> tuple[list[dict[str, Any]], int]:
    """New filings first; what is left of the page limit goes to the readings of an earlier version."""
    done, used = _read_new(conn, items, fetch, limit, anchors)
    return done, used + reread(conn, fetch, limit - used, anchors)


def load_facts(folder: Path, cik: str) -> dict[str, Any] | None:
    path = folder / f"CIK{int(cik):010d}.json.gz"
    return json.loads(gzip.decompress(path.read_bytes())) if path.exists() else None


def confirm_pending(conn: sqlite3.Connection, folder: Path) -> int:
    """Compare the figures still pending with the company's XBRL, only when its stored file is newer than the last
    comparison. Local files only. Returns the filings that got an answer."""
    schema(conn)
    answered = 0
    for accession, ticker, cik, numbers_json, seen in conn.execute(
            "SELECT accession, ticker, cik, numbers_json, facts_mtime FROM press_release WHERE status='read'"
            " AND numbers_json LIKE '%\"check\": \"pending\"%'").fetchall():
        path = folder / f"CIK{int(cik):010d}.json.gz"
        try:
            mtime = path.stat().st_mtime
            if seen is not None and mtime <= seen:
                continue
            checked = json.dumps(confirm(load_facts(folder, cik) or {}, json.loads(numbers_json)))
        except (OSError, ValueError, EOFError, zlib.error) as exc:
            if path.exists():
                print(f"[PRESS] {ticker} companyfacts unreadable: {type(exc).__name__}", flush=True)
            continue
        conn.execute("UPDATE press_release SET numbers_json=?, facts_mtime=? WHERE accession=?",
                     (checked, mtime, accession))
        answered += checked != numbers_json
    conn.commit()
    return answered


def accuracy(conn: sqlite3.Connection) -> dict[str, Any]:
    """How many of this version's figures the 10-Q or 10-K confirmed, of those it could be compared with. ``new``: the
    releases first read by this version, the fair test; ``read_again``: old ones, some of which it was corrected on."""
    out = {}
    for group, test in (("new", "IS NULL"), ("read_again", "IS NOT NULL")):
        checks = [f.get("check") for (n,) in conn.execute(
            f"SELECT numbers_json FROM press_release WHERE status='read' AND reader_version = ? AND reread_at {test}",
            (READER_VERSION,)) for f in json.loads(n or "{}").values()]
        right, compared = checks.count("confirmed"), checks.count("confirmed") + checks.count("differs")
        out[group] = {"compared": compared, "right": right,
                      "right_pct": round(right / compared * 100, 1) if compared else None}
    return out


def refresh_events(conn: sqlite3.Connection) -> int:
    """Figures and tags of the journal's press-release events after a re-read or a comparison. An event whose figures
    became unknown stays, with unknown tags: the company did announce that day. Its measured reaction is not touched."""
    changed = 0
    for accession, numbers_json, results_json in conn.execute(
            "SELECT p.accession, p.numbers_json, e.results_json FROM press_release p JOIN earnings_event e"
            " ON e.accession = p.accession WHERE e.cadence = 'press_release'").fetchall():
        numbers = json.loads(numbers_json or "{}")
        if json.dumps(numbers) != results_json:
            conn.execute("UPDATE earnings_event SET results_json=?, tags_json=? WHERE accession=?",
                         (json.dumps(numbers), json.dumps(press_tags(numbers)), accession))
            changed += 1
    conn.commit()
    return changed


def to_journal(conn: sqlite3.Connection, price_dir: Path) -> int:
    """Every read press release becomes an event of the results journal (once); its reaction is measured from the
    filing day like any other event and its tags join the journal's tests by themselves."""
    import earnings_journal as ej
    import price_history_store as phs

    ej.schema(conn)
    known = {r[0] for r in conn.execute("SELECT accession FROM earnings_event")}
    spy = phs.load("SPY", price_dir)
    stamp, added = datetime.now(timezone.utc).isoformat(), 0
    for accession, ticker, cik, filed, numbers_json, items in conn.execute(
            "SELECT accession, ticker, cik, filed, numbers_json, items FROM press_release WHERE status='read'").fetchall():
        if accession in known or spy is None:
            continue
        numbers = json.loads(numbers_json or "{}")
        moves = ej.reaction(phs.load(ticker, price_dir), spy, date.fromisoformat(filed))
        conn.execute("INSERT INTO earnings_event VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (accession, ticker, cik, "8-K 2.02" if "2.02" in (items or "") else "6-K press release", filed,
                      None, "press_release", json.dumps(numbers),
                      json.dumps(press_tags(numbers)), None, moves["reaction_pct"], moves["drift5_pct"],
                      moves["drift20_pct"], stamp, int(all(v is not None for v in moves.values()))))
        added += 1
    conn.commit()
    return added


def sec_fetcher(user_agent: str, limiter: Any = None) -> Fetch:
    from urllib import request

    def fetch(url: str) -> str:
        if limiter is not None and not limiter.permit("sec", max_interval_wait_seconds=1.0).permitted:
            raise RuntimeError("SEC rate limit")
        req = request.Request(url, headers={"User-Agent": user_agent, "Accept-Encoding": "identity"})
        with request.urlopen(req, timeout=30) as response:
            return response.read().decode("utf-8", "replace")
    return fetch


def main(argv: list[str] | None = None) -> int:
    import periodic_filing
    import price_history_store as phs

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--shortlist", type=Path, default=ROOT / "output" / "babis_shortlist_latest.json")
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "earnings_journal.db")
    parser.add_argument("--registry", type=Path, default=ROOT / "data" / "research_registry.db")
    parser.add_argument("--sec-tickers", type=Path, default=periodic_filing.DEFAULT_TICKERS)
    parser.add_argument("--companyfacts", type=Path, default=periodic_filing.DEFAULT_DIR)
    parser.add_argument("--prices", type=Path, default=phs.DEFAULT_DIR)
    parser.add_argument("--limit", type=int, default=MAX_FILINGS)
    parser.add_argument("--env", type=Path, default=ROOT / ".env")
    parser.add_argument("--lookback-days", type=int, default=LOOKBACK_DAYS)
    args = parser.parse_args(argv)
    from provider_rate_limiter import SharedProviderRateLimiter
    from research_workflow_orchestrator import load_env

    load_env(args.env)  # SEC_USER_AGENT, never printed
    agent = os.getenv("SEC_USER_AGENT", "").strip()
    if not agent:
        print(json.dumps({"status": "no SEC user agent configured"}))
        return 0
    import research_universe

    tickers = set(research_universe.company_tickers(args.shortlist.parent))  # every listed company
    mapping = {t: c for t, c in periodic_filing.ticker_to_cik(args.sec_tickers).items() if t in tickers}
    items = candidates(args.registry, mapping, date.today() - timedelta(days=args.lookback_days))

    def anchors(cik: str, filed: date) -> dict[str, Anchor]:
        raw = load_facts(args.companyfacts, cik)
        return anchors_from(raw, filed) if raw else {}

    args.db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.db)) as conn:
        read, pages = night(conn, items, sec_fetcher(agent, SharedProviderRateLimiter()), args.limit, anchors)
        confirm_pending(conn, args.companyfacts)
        added, corrected = to_journal(conn, args.prices), refresh_events(conn)
        waiting = conn.execute("SELECT COUNT(*) FROM press_release WHERE COALESCE(reader_version, 1) < ? AND status IN"
                               " ('read', 'no_anchored_figure', 'no_exhibit')", (READER_VERSION,)).fetchone()[0]
        right = accuracy(conn)
    print(json.dumps({"filings_seen": len(items), "pages": pages, "results_read": len(read), "journal_events": added,
                      "events_corrected": corrected, "old_readings_waiting": waiting, "accuracy": right}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
