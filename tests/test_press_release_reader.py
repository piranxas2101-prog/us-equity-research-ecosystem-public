"""Press-release reader: figures only when anchored on the SEC's prior-year quarter, whatever the column layout;
tags for the journal; the feature registry offers every source's tags with unknown kept unknown."""
from __future__ import annotations

from datetime import date
import gzip
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import feature_registry as fr
import press_release_reader as prr


def table(header: list[str], rows: list[list[str]]) -> str:
    def tr(cells: list[str]) -> str:
        return "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"
    return "<table>" + tr(header) + tr(["(in millions, except per share)"]) + "".join(tr(r) for r in rows) + "</table>"


def anchor(prior: float, *between: float, older: tuple[float, ...] = ()) -> dict:
    return {"prior": prior, "prior_end": "2025-09-30", "period": "quarter", "between": list(between), "older": list(older)}


ANCHORS = {"revenue": anchor(11_510_307_000.0, 12_051e6, 12_250e6, 12_560e6),
           "net_income": anchor(2_546_916_000.0, 2_419e6, 5_283e6, 3_401e6), "eps_diluted": anchor(1.20)}


def fact(start: str, end: str, val: float, filed: str, form: str = "10-Q") -> dict:
    return {"start": start, "end": end, "val": val, "filed": filed, "form": form}


def facts(**concepts: list[dict]) -> dict:
    return {"facts": {"us-gaap": {name: {"units": {"USD/shares" if name.startswith("Earnings") else "USD": rows}}
                                  for name, rows in concepts.items()}}}


def index_page(*types: str, items: str = "Item 2.02", suffix: str = "htm") -> str:
    rows = "".join(f'<tr><td>{i}</td><td>x</td><td><a href="/e{i}.{suffix}">e</a></td><td>{t}</td></tr>'
                   for i, t in enumerate(types, 1))
    return f'<div class="formGrouping">{items}</div><table class="tableFile">{rows}</table>'


class ReadTests(unittest.TestCase):
    def test_a_row_of_quarters_reads_the_same_quarter_one_year_on(self):  # Netflix's letter layout
        html = table(["", "Q3'25", "Q4'25", "Q1'26", "Q2'26", "Q3'26", "Q4'26 Forecast"],
                     [["Revenue", "$ 11,510", "12,051", "12,250", "12,560", "12,874", "13,442"],
                      ["Net Income", "2,547", "2,419", "5,283", "3,401", "3,664", "2,787"]])
        got = prr.read_tables(html, ANCHORS)
        self.assertEqual((got["revenue"]["current"], got["net_income"]["current"]), (12_874e6, 3_664e6))
        self.assertEqual(got["revenue"]["layout"], "quarter_row")

    def test_current_first_and_prior_first_tables(self):
        current_first = table(["", "Three Months Ended September 30, 2026", "2025"],
                              [["Total revenues", "12,874", "11,510"], ["Diluted", "$ 1.45", "$ 1.20"]])
        got = prr.read_tables(current_first, ANCHORS)
        self.assertEqual((got["revenue"]["current"], got["eps_diluted"]["current"]), (12_874e6, 1.45))
        prior_first = table(["", "2025", "2026"], [["Net sales", "11,510", "12,874"]])
        self.assertEqual(prr.read_tables(prior_first, ANCHORS)["revenue"]["current"], 12_874e6)

    def test_a_previous_quarter_column_is_never_taken_for_the_new_one(self):  # Intuitive Surgical's layout
        html = table(["", "Q3 2026", "Q2 2026", "Q3 2025"], [["Total revenue", "3,048.7", "2,892.3", "2,505.1"]])
        self.assertEqual(prr.read_tables(html, {"revenue": anchor(2_505.1e6, 2_892.3e6)})["revenue"]["current"], 3_048.7e6)
        dates = table(["", "Sep 30, 2026", "Jun 30, 2026", "Sep 30, 2025"],
                      [["Total revenue", "3,048.7", "2,892.3", "2,505.1"]])
        self.assertEqual(prr.read_tables(dates, {"revenue": anchor(2_505.1e6, 2_892.3e6)})["revenue"]["current"], 3_048.7e6)
        # the quarter between is not one the SEC holds: the columns are not proven
        self.assertEqual(prr.read_tables(dates, {"revenue": anchor(2_505.1e6)}), {})
        # the previous quarter beside the prior year, the new one missing from the row
        two = table(["", "Q2 2026", "Q3 2025"], [["Total revenue", "2,892.3", "2,505.1"]])
        self.assertEqual(prr.read_tables(two, {"revenue": anchor(2_505.1e6, 2_892.3e6)}), {})

    def test_a_dash_in_the_new_quarter_never_lets_its_neighbour_take_the_place(self):
        html = table(["", "Q3 2026", "Q2 2026", "Q3 2025"], [["Total revenue", "—", "2,900.0", "2,505.1"]])
        self.assertEqual(prr.read_tables(html, {"revenue": anchor(2_505.1e6)}), {})
        self.assertEqual(prr.row_values(["Revenue", "$ 5", "$ -", "—", "12%", "(7)"]), [5.0, None, None, -7.0])

    def test_five_quarters_newest_first_need_the_known_quarters_between(self):
        cells = [["", "Q3", "Q2", "Q1", "Q4", "Q3"], ["Revenue", "130", "120", "110", "105", "100"]]
        html = table(["", "2026", "2025"], cells)
        self.assertEqual(prr.read_tables(html, {"revenue": anchor(100e6, 105e6, 110e6)})["revenue"]["current"], 130e6)
        self.assertEqual(prr.read_tables(html, {"revenue": anchor(100e6, 105e6)}), {})
        backwards = table(["", "2025", "2026"], [[c[0], *c[:0:-1]] for c in cells])
        self.assertEqual(prr.read_tables(backwards, {"revenue": anchor(100e6, 105e6, 110e6)})["revenue"]["current"], 130e6)
        self.assertEqual(prr.read_tables(backwards, {"revenue": anchor(100e6, 105e6)}), {})
        named = table(["", "Q3 26", "Q2 26", "Q1 26", "Q4 25", "Q3 25"], cells[1:])  # the header says it by itself
        self.assertEqual(prr.read_tables(named, {"revenue": anchor(100e6)})["revenue"]["current"], 130e6)

    def test_quarters_named_only_in_a_title_leave_the_columns_to_the_years(self):
        html = table(["Q3 2026 compared with Q2 2026 and Q3 2025"], [["", "2026", "2025"], ["Revenue", "130", "100"]])
        self.assertEqual(prr.read_tables(html, {"revenue": anchor(100e6)})["revenue"]["current"], 130e6)

    def test_a_full_year_among_the_quarters_is_never_the_new_quarter(self):  # review 2026-12-23, finding 1
        rows = [["Net income", "10.0", "10.4", "10.8", "11.2", "42.4", "13.0"],
                ["Diluted", "1.00", "1.02", "1.05", "1.10", "4.17", "1.30"]]
        held = {"net_income": anchor(10.0e6, 10.4e6, 10.8e6, 11.2e6), "eps_diluted": anchor(1.0, 1.02, 1.05)}
        got = prr.read_tables(table(["", "Q1'26", "Q2'26", "Q3'26", "Q4'26", "FY 2026", "Q1'27"], rows), held)
        self.assertEqual((got["net_income"]["current"], got["eps_diluted"]["current"]), (13.0e6, 1.30))
        year = table(["", "Q1", "Q2", "Q3", "Q4", "Full year"], [r[:-1] for r in rows])
        self.assertEqual(prr.read_tables(year, held), {})

    def test_one_quarter_in_two_columns_is_not_proven(self):  # second review 2026-12-23, finding 1
        held = {"revenue": anchor(100e6), "net_income": anchor(10e6)}
        parts = [f"Q3 {y} {p}" for y in (2026, 2025) for p in ("Americas", "Europe", "Total")]
        self.assertEqual(prr.read_tables(table(["", *parts], [["Revenue", "80", "50", "130", "60", "40", "100"]]), held), {})
        kinds = [f"Q3 {y} {k}" for y in (2026, 2025) for k in ("Adjusted", "GAAP")]
        self.assertEqual(prr.read_tables(table(["", *kinds], [["Net income", "16.0", "13.0", "12.0", "10.0"]]), held), {})

    def test_adjusted_earnings_are_never_taken_for_the_reported_ones(self):
        # last year nothing was left out, so the adjusted figure of last year equals the reported one and proves nothing
        held = {"net_income": anchor(12e6), "eps_diluted": anchor(1.20)}
        head, income, eps = ["", "Q3 2026", "Q3 2025"], ["Net income", "16.0", "12.0"], ["Diluted", "1.60", "1.20"]
        plain = table(head, [income, eps])

        def read(html: str) -> tuple[set[str], set[str]]:
            return set(prr.read_tables(html, held)), set(prr.read_unanchored(html))
        self.assertEqual(read(plain), ({"net_income", "eps_diluted"}, {"net_income"}))
        for html in (table(head, [["Non-GAAP results"], income, eps]), table(head, [["Adjusted earnings"], income, eps]),
                     table(head, [["Highlights"], ["Cash", "5", "4"], ["Adjusted earnings"], income, eps]),
                     table(["Non-IFRS measures", *head[1:]], [income, eps]),
                     table(["", "Adjusted Q3 2026", "Adjusted Q3 2025"], [income, eps]),
                     table(["", "2026 As Adjusted", "2025"], [income, eps]),
                     table(["Adjusted results"], [head, ["Total"], income, eps]),
                     "<p>Adjusted Results</p><p>(in thousands)</p>" + plain, "<p>Adjusted Results (Unaudited)</p>" + plain,
                     "<p>Non\u2011GAAP results</p>" + plain, "<p>Non\u2013GAAP results</p>" + plain,
                     table(head, [["Underlying earnings (in millions)"], income, eps]),
                     table(["", "Q3 2026", "Q3 2025"], [["", "Adjusted", "Adjusted"], income, eps]),
                     table(head, [["Net income attributable to Acme, as adjusted", "16.0", "12.0"], ["", "1", "1"]])):
            self.assertEqual(read(html), (set(), set()), html)
        for html in ("<p>Reconciliation of net income to adjusted net income</p>" + plain,
                     table(head, [["Non-GAAP gross margin", "61%", "58%"], ["Adjusted margin", "n/a", "\u2014"], income, eps]),
                     table(head, [["Costs and expenses, excluding depreciation:"], income, eps]),
                     table(head, [["Earnings per share (adjusted for the 2-for-1 stock split)"], income, eps]),
                     "<p>Adjusted results</p>" + table(head, [["As reported"], income, eps]),
                     "<p>See Adjusted Results below.</p>" + plain,
                     table(head, [["Adjusted EBITDA"], income, eps]), "<p>Adjusted results</p>" + table(["a"], [["b"]]) + plain,
                     "<p>" + "Adjusted earnings are explained at the end of this text; " * 4 + "</p>" + plain):
            self.assertEqual(read(html), ({"net_income", "eps_diluted"}, {"net_income"}), html)
        restated = table(["", "2026", "2025 As Adjusted (1)"], [income, eps])  # last year restated, not adjusted earnings
        self.assertEqual(read(restated)[0], {"net_income", "eps_diluted"})

    def test_a_reported_table_with_an_adjusted_margin_still_contradicts_the_adjusted_table(self):
        head, held = ["", "Q3 2026", "Q3 2025"], {"net_income": anchor(12e6)}
        reported = table(head, [["Adjusted operating margin", "12.5%", "11.9%"], ["Net income", "9.0", "12.0"]])
        other = "<p>Adjusted Results (Unaudited)</p>" + table(head, [["Net income", "16.0", "12.0"], ["x", "1", "1"]])
        for html in (reported + other, other + reported):
            self.assertEqual(prr.read_tables(html, held)["net_income"]["current"], 9e6)

    def test_the_reported_figure_beside_an_adjusted_section_is_read(self):
        html = table(["", "Q3 2026", "Q3 2025"], [["Net income", "9.0", "12.0"], ["Adjusted"], ["Net income", "16.0", "12.0"]])
        self.assertEqual(prr.read_tables(html, {"net_income": anchor(12e6)})["net_income"]["current"], 9e6)
        self.assertEqual(prr.read_unanchored(html)["net_income"]["current"], 9.0)

    def test_year_to_date_columns_named_by_their_quarter(self):
        held = {"net_income": anchor(10e6)}
        for header, row in ((["", "Q3 2026", "Q3 2025", "Q3 2026 YTD", "Q3 2025 YTD"], ["13.0", "10.0", "36.0", "29.0"]),
                            (["", "Q3 YTD 2026", "Q3 YTD 2025", "Q3 2026", "Q3 2025"], ["36.0", "29.0", "13.0", "10.0"])):
            got = prr.read_tables(table(header, [["Net income", *row]]), held)
            self.assertEqual(got["net_income"]["current"], 13e6, header)

    def test_the_header_names_the_next_year_not_any_other(self):
        years = table(["", "Q3 2024", "Q3 2025", "Q3 2026"], [["Revenue", "90", "100", "130"]])
        self.assertEqual(prr.read_tables(years, {"revenue": anchor(100e6)})["revenue"]["current"], 130e6)
        gone = table(["", "Q3 2025", "Q3 2027 Outlook", "Q2 2025"], [["Revenue", "100", "140", "95"]])
        self.assertEqual(prr.read_tables(gone, {"revenue": anchor(100e6)}), {})

    def test_columns_without_a_figure_do_not_shift_a_row_of_quarters(self):
        header = ["", "Q3 2025", "Q4 2025", "Q1 2026", "Q2 2026", "Q/Q", "Q3 2026", "Q4 2026 Outlook"]
        held = {"revenue": anchor(100e6, 104e6, 108e6, 112e6)}
        for change in ("4%", "4"):
            row = ["Revenue", "100", "104", "108", "112", change, "130", "140"]
            self.assertEqual(prr.read_tables(table(header, [row]), held)["revenue"]["current"], 130e6)
        blank = [c for c in header if c != "Q/Q"]
        self.assertEqual(prr.read_tables(table(blank, [["Revenue", "100", "", "108", "112", "130", "140"]]), held), {})

    def test_the_quarters_of_last_year_alone_hold_no_new_quarter(self):
        html = table(["", "Mar 31, 2025", "Jun 30, 2025", "Sep 30, 2025"], [["Diluted", "0.90", "1.00", "1.05"]])
        self.assertEqual(prr.read_tables(html, {"eps_diluted": anchor(1.0)}), {})

    def test_two_columns_for_each_year_are_not_two_years(self):  # finding 6
        html = table(["", "2025", "2026"], [["", "As reported", "As adjusted", "As reported", "As adjusted"],
                                            ["Revenue", "100", "103", "125", "126"]])
        self.assertEqual(prr.read_tables(html, {"revenue": anchor(100e6)}), {})
        for unit in (["", *["US$"] * 4], ["In millions", *["US$"] * 4]):  # second review, finding 3
            html = table(["", "2025", "2026"], [unit, ["Revenue", "100", "103", "125", "126"]])
            self.assertEqual(prr.read_tables(html, {"revenue": anchor(100e6)}), {})
        translated = table(["", "2025", "2026"], [["", "RMB", "RMB", "US$"], ["Revenue", "100", "125", "18"]])
        self.assertEqual(prr.read_tables(translated, {"revenue": anchor(100e6)})["revenue"]["current"], 125e6)
        change = table(["", "2025", "2026", "Change"], [["Revenue", "100", "125", "25"]])
        self.assertEqual(prr.read_tables(change, {"revenue": anchor(100e6)})["revenue"]["current"], 125e6)

    def test_the_finer_of_two_agreeing_figures_is_kept(self):  # finding 3
        words = table(["", "2026", "2025"], [["Revenue", "$ 3.0", "$ 2.5"]])
        full = table(["", "2026", "2025"], [["Total revenues", "3,048.7", "2,505.1"]])
        for html in (words + full, full + words):
            got = prr.read_tables(html, {"revenue": anchor(2_505.1e6)})["revenue"]
            self.assertAlmostEqual(got["current"], 3_048.7e6)
            self.assertAlmostEqual(got["step"], 0.1e6)
        small = table(["", "2026", "2025"], [["Net income", "$0.9", "$2.0"]]) + \
            table(["", "2026", "2025"], [["Net income", "857", "2,000"]])
        self.assertEqual(prr.read_tables(small, {"net_income": anchor(2.0e6)})["net_income"]["current"], 857e3)

    def test_a_revenue_printed_too_coarsely_is_unknown(self):  # second review, finding 4
        coarse = table(["", "2026", "2025"], [["Revenue", "3", "2"], ["Net income", "3", "2"]])
        got = prr.read_tables(coarse, {"revenue": anchor(2.003e6), "net_income": anchor(2.003e6)})
        self.assertEqual(list(got), ["net_income"])  # its sign is what counts
        finer = table(["", "2026", "2025"], [["Revenue", "2,551", "2,003"], ["Other", "1", "1"]])
        self.assertEqual(prr.read_tables(coarse + finer, {"revenue": anchor(2.003e6)})["revenue"]["current"], 2_551e3)

    def test_a_footnote_or_a_word_keeps_the_place_of_its_column(self):  # finding 4
        self.assertEqual(prr.row_values(["Diluted", "1.30 (1)", "130.0*", "5 (a)", "N/A", "NM", "12%", "RMB", "(3)", "4 bps"]),
                         [1.30, 130.0, 5.0, None, None, -3.0])
        html = table(["", "Q1 2027", "Q4 2026", "Q1 2026"], [["Diluted", "n/m", "1.10", "1.00"]])
        self.assertEqual(prr.read_tables(html, {"eps_diluted": anchor(1.0)}), {})

    def test_year_to_date_columns_are_never_read_and_eps_follows_earnings(self):  # Pegasystems' layout
        html = table(["", "Three months 2026", "2025", "Nine months 2026", "2025"],
                     [["Net income", "14,092", "43,364", "60,190", "158,863"], ["Diluted", "0.08", "0.24", "0.35", "0.86"]])
        anchors = {"net_income": anchor(43_364e3), "eps_diluted": anchor(0.24, 0.08)}
        got = prr.read_tables(html, anchors)
        self.assertEqual(got["net_income"]["current"], 14_092e3)
        self.assertNotIn("eps_diluted", got)  # 0.08 equals the last quarter; 0.35 is nine months: unknown

    def test_the_share_of_others_is_not_the_companys_net_income(self):  # Dow
        html = table(["", "2026", "2025"], [["Net income attributable to noncontrolling interests", "67", "62"]])
        self.assertEqual(prr.read_tables(html, {"net_income": anchor(62e6)}), {})
        both = table(["", "2026", "2025"], [["Net income attributable to shareholders and non-controlling interests",
                                             "67", "62"]])
        self.assertEqual(prr.read_tables(both, {"net_income": anchor(62e6)})["net_income"]["current"], 67e6)

    def test_an_older_quarter_is_not_the_new_one(self):  # Ball: the four quarters of last year, 3,347 beside 3,338
        html = table(["", "First", "Second", "Third", "Fourth"], [["Net sales", "3,097", "3,338", "3,379", "3,347"]])
        got = {"revenue": anchor(3_379e6, 3_347e6, older=(3_097e6, 3_338e6))}
        self.assertEqual(prr.read_tables(html, got), {})

    def test_two_proven_figures_that_disagree_are_unknown(self):  # Allison: a part of the company beside the whole
        part = table(["", "2026", "2025"], [["Net sales", "881", "693"]])
        whole = table(["", "2026", "2025"], [["Net sales", "1,534", "693"]])
        self.assertEqual(prr.read_tables(part + whole, {"revenue": anchor(693e6)}), {})
        near = table(["", "2026", "2025"], [["Net sales", "1,620", "693"]])
        self.assertEqual(prr.read_tables(whole + near, {"revenue": anchor(693e6)}), {})
        rounded = table(["", "2026", "2025"], [["Net sales", "1,534.4", "693.2"]])
        self.assertEqual(prr.read_tables(whole + rounded, {"revenue": anchor(693e6)})["revenue"]["current"], 1_534.4e6)

    def test_a_year_to_date_or_segment_cell_is_not_taken_for_the_quarter(self):
        self.assertFalse(prr.plausible("revenue", 7_051.9, 2_133.3))   # nine months against a quarter
        self.assertFalse(prr.plausible("revenue", 147.6, 1_544.9))     # a segment line
        self.assertFalse(prr.plausible("revenue", 12_470.0, 12_470.0))  # the prior cell again
        self.assertFalse(prr.plausible("eps_diluted", 15.8, 1.22))
        self.assertTrue(prr.plausible("revenue", 3_048.7, 2_505.1))
        self.assertTrue(prr.plausible("net_income", 32.4, 7.1))
        self.assertFalse(prr.plausible("net_income", 210.0, 5_152.0))  # another table's line

    def test_without_an_anchor_or_with_a_foreign_magnitude_nothing_is_read(self):
        html = table(["", "2026", "2025"], [["Revenue", "999", "888"], ["Net income", "2.8", "2,547"]])
        self.assertEqual(prr.read_tables(html, ANCHORS), {})   # 888 is not the SEC's 11,510; 2.8 is a per-share cell
        self.assertEqual(prr.read_tables(html, {}), {})

    def test_numbers_and_tags(self):
        self.assertEqual((prr.to_number("(1,234)"), prr.to_number("$ 5.87"), prr.to_number("—")), (-1234.0, 5.87, None))
        tags = prr.press_tags({"revenue": {"current": 112.0, "prior": 100.0},
                               "net_income": {"current": 5.0, "prior": -3.0}})
        self.assertEqual(tags, {"pr_revenue_growth": "10..25%", "pr_profit": "turned_profit", "pr_eps": None,
                                "pr_verified": "yes"})

    def test_the_index_page_gives_items_and_the_exhibit(self):
        html = ('<div class="formGrouping">Items Item 2.02: Results of Operations Item 9.01: Exhibits</div>'
                '<table class="tableFile"><tr><td>2</td><td>Press</td><td><a href="/Archives/x/ex991.htm">ex991.htm'
                '</a></td><td>EX-99.1</td><td>10</td></tr></table>')
        self.assertEqual(prr.read_index(html), {"items": ["2.02", "9.01"],
                                                "exhibits": ["https://www.sec.gov/Archives/x/ex991.htm"]})

    def test_a_link_through_the_viewer_opens_the_document_itself(self):  # 79 filings of the journal, among them AZ, PHOS
        page = index_page("EX-99.1").replace('href="/', 'href="/ix?doc=/')
        self.assertIn("ix?doc=", page)
        self.assertEqual(prr.read_index(page)["exhibits"], prr.read_index(index_page("EX-99.1"))["exhibits"])

    def test_the_release_is_found_under_every_name_the_companies_use(self):  # ACN, CTAS, GIS file it as EX-99
        for name in ("EX-99", "EX-99.01", "EX-99.A", "EX-99.I", "EX-99.PRESSRELEASE"):
            self.assertEqual(prr.read_index(index_page("8-K", name))["exhibits"], ["https://www.sec.gov/e2.htm"], name)
        self.assertEqual(prr.read_index(index_page("EX-99.2", "EX-99", "EX-99.1"))["exhibits"],
                         [f"https://www.sec.gov/e{i}.htm" for i in (3, 2, 1)])
        self.assertEqual(prr.read_index(index_page("EX-99.1", suffix="pdf"))["exhibits"], [])
        self.assertEqual(prr.read_index(index_page("EX-10.1"))["exhibits"], [])


class AnchorTests(unittest.TestCase):
    """The two bugs of the first reader (2026-12-23): the new quarter taken for the "last" one when the 10-Q was already
    in, and net income anchored on a half-year when the company tags no revenue."""

    QUARTERS = [("2025-07-01", "2025-09-30", 100.0, "2025-10-30"), ("2025-10-01", "2025-12-31", 105.0, "2026-02-20"),
                ("2026-01-01", "2026-03-31", 110.0, "2026-04-30"), ("2026-04-01", "2026-06-30", 120.0, "2026-07-30")]

    def rows(self, factor: float = 1.0) -> list[dict]:
        return [fact(a, b, v * factor, f) for a, b, v, f in self.QUARTERS]

    def test_a_10q_filed_the_same_day_does_not_hide_the_new_quarter(self):
        raw = facts(Revenues=self.rows() + [fact("2026-07-01", "2026-09-30", 130.0, "2026-10-29")])
        got = prr.anchors_from(raw, date(2026, 10, 29))["revenue"]
        self.assertEqual((got["prior"], got["prior_end"], got["between"]), (100.0, "2025-09-30", [105.0, 110.0, 120.0]))
        html = table(["", "Q3 2026", "Q3 2025"], [["Revenue", "130", "100"]])
        self.assertEqual(prr.read_tables(html, {"revenue": got})["revenue"]["current"], 130.0)

    def test_net_income_keeps_its_own_quarter_when_revenue_is_not_tagged(self):
        half = fact("2025-01-01", "2025-06-30", 190.0, "2025-07-30")
        got = prr.anchors_from(facts(NetIncomeLoss=self.rows() + [half]), date(2026, 10, 29))
        self.assertEqual((got["net_income"]["prior"], got["net_income"]["period"]), (100.0, "quarter"))
        self.assertNotIn("revenue", got)

    def test_eps_filed_after_the_release_is_not_known_yet(self):
        rows = self.rows(0.01) + [fact("2026-07-01", "2026-09-30", 1.3, "2026-11-05")]
        got = prr.anchors_from(facts(EarningsPerShareDiluted=rows), date(2026, 10, 29))["eps_diluted"]
        self.assertEqual((got["prior"], got["between"]), (1.0, [1.05, 1.1, 1.2]))

    def test_a_prior_year_quarter_that_is_missing_gives_no_anchor(self):
        old = [fact("2024-01-01", "2024-03-31", 90.0, "2024-04-30"), fact("2025-04-01", "2025-06-30", 95.0, "2025-07-30")]
        self.assertEqual(prr.anchors_from(facts(Revenues=old), date(2026, 11, 20)), {})  # 508 days: another quarter


    def test_a_late_annual_release_is_compared_with_the_quarter_it_announces(self):  # finding 2a
        rows = self.rows() + [fact("2026-07-01", "2026-09-30", 130.0, "2026-10-29")]
        got = prr.anchors_from(facts(Revenues=rows), date(2027, 3, 28))["revenue"]  # Q1 2026 ended 362 days before
        self.assertEqual((got["prior"], got["prior_end"], got["between"]), (105.0, "2025-12-31", [110.0, 120.0, 130.0]))

    def test_an_early_annual_release_without_last_years_fourth_quarter_has_no_anchor(self):  # finding 2b
        eps = [fact(a, b, v / 100, f) for a, b, v, f in self.QUARTERS if b != "2025-12-31"]
        eps.append(fact("2026-07-01", "2026-09-30", 1.3, "2026-10-29"))
        got = prr.anchors_from(facts(EarningsPerShareDiluted=eps), date(2027, 1, 20))
        self.assertEqual(got, {})  # the third quarter was announced in October: it is not today's news

    def test_the_first_quarter_after_an_unknown_fourth_keeps_its_anchor(self):
        revenue = self.rows() + [fact("2026-07-01", "2026-09-30", 130.0, "2026-10-29"),
                                 fact("2026-01-01", "2026-12-31", 500.0, "2027-02-20", "10-K")]
        eps = [fact(a, b, v / 100, f) for a, b, v, f in self.QUARTERS] + [fact("2026-07-01", "2026-09-30", 1.3, "2026-10-29")]
        got = prr.anchors_from(facts(Revenues=revenue, EarningsPerShareDiluted=eps), date(2027, 4, 29))
        self.assertEqual({k: v["prior_end"] for k, v in got.items()}, {"revenue": "2026-03-31", "eps_diluted": "2026-03-31"})

    def test_a_company_the_sec_store_holds_little_of_keeps_an_anchor_that_can_only_be_one_quarter(self):  # PPL, IDA
        rows = self.rows()[:2]  # nothing after December 2025
        self.assertEqual(prr.anchors_from(facts(Revenues=rows), date(2026, 11, 6))["revenue"]["prior_end"], "2025-09-30")
        # ten days after the quarter's end it could as well be the late report of the quarter before
        self.assertEqual(prr.anchors_from(facts(Revenues=rows), date(2026, 10, 10)), {})

    def test_a_mistyped_future_period_does_not_remove_the_anchors(self):
        raw = facts(Revenues=self.rows() + [fact("2029-01-01", "2029-03-31", 1.0, "2026-07-29")])
        self.assertEqual(prr.anchors_from(raw, date(2026, 10, 29))["revenue"]["prior_end"], "2025-09-30")

    def test_a_10q_filed_the_day_before_its_release(self):
        raw = facts(Revenues=self.rows() + [fact("2026-07-01", "2026-09-30", 130.0, "2026-10-28")])
        got = prr.anchors_from(raw, date(2026, 10, 29))["revenue"]
        self.assertEqual((got["prior_end"], got["between"]), ("2025-09-30", [105.0, 110.0, 120.0]))


class ConfirmTests(unittest.TestCase):
    NUMBERS = {"revenue": {"current": 130.0, "prior": 100.0, "prior_end": "2025-09-30", "period": "quarter"}}

    def check(self, *values: float) -> str:
        rows = [fact("2026-07-01", "2026-09-30", v, "2026-11-05") for v in values]
        return prr.confirm(facts(Revenues=rows), self.NUMBERS)["revenue"]["check"]

    def test_the_companys_own_xbrl_confirms_or_corrects(self):
        self.assertEqual((self.check(130.2), self.check(120.0), self.check()), ("confirmed", "differs", "pending"))

    def test_a_rounded_figure_is_compared_at_its_own_rounding(self):  # finding 3
        raw = facts(Revenues=[fact("2026-07-01", "2026-09-30", 3_048.7e6, "2026-11-05")])
        for step, check in ((0.1e9, "confirmed"), (0.01e9, "differs")):
            figure = {"revenue": {**self.NUMBERS["revenue"], "current": 3.0e9, "step": step}}
            self.assertEqual(prr.confirm(raw, figure)["revenue"]["check"], check)

    def test_a_figure_printed_too_coarsely_proves_nothing(self):  # second review, finding 4
        for truth, check in ((2.55e6, "too_coarse"), (3.45e6, "too_coarse"), (9e6, "differs")):
            raw = facts(NetIncomeLoss=[fact("2026-07-01", "2026-09-30", truth, "2026-11-05")])
            figure = {"net_income": {**self.NUMBERS["revenue"], "current": 3e6, "step": 1e6}}
            got = prr.confirm(raw, figure)
            self.assertEqual(got["net_income"]["check"], check)
            self.assertEqual(prr.confirm({}, got), got)  # settled
        raw = facts(EarningsPerShareDiluted=[fact("2026-07-01", "2026-09-30", 0.05, "2026-11-05")])
        cents = {"eps_diluted": {**self.NUMBERS["revenue"], "current": 0.05, "step": 0.01}}
        self.assertEqual(prr.confirm(raw, cents)["eps_diluted"]["check"], "confirmed")  # printed as everywhere

    def test_an_answer_is_never_changed_by_a_later_restatement(self):  # finding 7
        settled = {"revenue": {**self.NUMBERS["revenue"], "check": "confirmed"}}
        raw = facts(Revenues=[fact("2026-07-01", "2026-09-30", 90.0, "2027-11-05")])
        self.assertEqual(prr.confirm(raw, settled), settled)

    def test_net_income_may_be_either_definition(self):
        numbers = {"net_income": {**self.NUMBERS["revenue"]}}
        raw = facts(NetIncomeLoss=[fact("2026-07-01", "2026-09-30", 125.0, "2026-11-05")],
                    ProfitLoss=[fact("2026-07-01", "2026-09-30", 130.0, "2026-11-05")])
        self.assertEqual(prr.confirm(raw, numbers)["net_income"]["check"], "confirmed")

    def test_a_loss_printed_without_brackets_is_a_loss(self):  # fourth review, F1
        def page(label, now, before, title="Three months ended September 30"):
            return f"<table>{''.join('<tr>' + ''.join(f'<td>{c}</td>' for c in r) + '</tr>' for r in ([title], ['', '2026', '2025'], [label, now, before]))}</table>"

        def read(html):
            got = prr.read_unanchored(html).get("net_income")
            return got and (got["current"], got["prior"])
        self.assertEqual(read(page("Net loss", "5,069", "12,229")), (-5069.0, -12229.0))                    # SLSR
        self.assertEqual(read(page("Net loss attributable to shareholders", "5,069", "12,229")), (-5069.0, -12229.0))
        self.assertEqual(read(page("Net loss", "(5,069)", "(12,229)")), (-5069.0, -12229.0))
        self.assertIsNone(read(page("Net loss", "(5,069)", "12,229")))  # a slip, or a profit last year: not known
        self.assertIsNone(read(page("Net loss", "5,069", "(12,229)")))
        for label in ("Net income", "Net income (loss)", "Net (loss) income", "Net earnings"):
            self.assertEqual(read(page(label, "5,069", "12,229")), (5069.0, 12229.0), label)
        self.assertEqual(read(page("Net loss", "5,069", "12,229") + page("Net loss", "(5,069)", "(12,229)")),
                         (-5069.0, -12229.0))
        self.assertIsNone(read(page("Net income", "5,069", "12,229") + page("Net income (loss)", "(5,069)", "(12,229)")))

    def test_three_and_six_months_in_one_title_start_with_the_quarter(self):  # fourth review, N1
        for title in ("Three and six months ended June 30", "3 and 9 months ended", "Three- and twelve-month periods"):
            self.assertEqual(prr.durations(title)[0], 3, title)
        self.assertEqual(prr.durations("Six months ended June 30"), [6])

    def test_a_figure_that_differs_gives_no_tag_and_an_unanchored_one_is_left_alone(self):
        wrong = {"revenue": {**self.NUMBERS["revenue"], "check": "differs"}}
        self.assertEqual(prr.press_tags(wrong), prr.press_tags({}))
        loose = {"revenue": {"current": 2.0, "prior": 1.0, "anchored": False}}
        self.assertEqual(prr.confirm(facts(), loose), loose)


class ForeignFilerTests(unittest.TestCase):
    """LAES and other foreign filers: half-year 6-K releases, no interim XBRL to anchor on."""

    def test_a_6k_is_read_from_the_years_in_its_header_and_marked_unverified(self):
        html = table(["", "H1 2026", "H1 2025"], [["Revenue", "11,151", "4,825"], ["Net loss", "(27,789)", "(20,030)"]])
        got = prr.read_unanchored(html)
        self.assertEqual((got["revenue"]["current"], got["revenue"]["anchored"]), (11_151.0, False))
        self.assertEqual(got["net_income"]["current"], -27_789.0)
        tags = prr.press_tags(got)
        self.assertEqual((tags["pr_profit"], tags["pr_verified"]), ("loss", "no"))
        self.assertEqual(prr.press_tags({})["pr_verified"], None)

    def test_without_two_consecutive_years_nothing_is_read(self):
        self.assertEqual(prr.read_unanchored(table(["", "Q2", "Q1"], [["Revenue", "10", "9"]])), {})

    def revenue(self, header: list[str], *cells: str, above: list[str] | None = None) -> tuple[float, float] | None:
        rows = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in
                       [*([above] if above else []), header, ["(in millions)"], ["Revenue", *cells]])
        got = prr.read_unanchored(f"<table>{rows}</table>").get("revenue")
        return got and (got["current"], got["prior"])

    def test_two_different_periods_side_by_side_are_never_compared(self):  # wrong readings found 2026-12-23
        for header, cells in ((["", "2026 - Q3", "2026 - Q2", "2025 - Q3"], ("348.0", "284.3", "177.1")),            # ERO
                              (["", "June 30, 2026", "Sept. 30, 2026", "Sept. 30, 2025"], ("546", "503", "461")),    # SOBO
                              (["", "September 30, 2025", "June 30, 2026", "September 30, 2026"], ("30", "20", "25")),  # CAN
                              (["", "30.09.2026", "31.12.2025"], ("84", "122"))):                                    # IFS
            self.assertIsNone(self.revenue(header, *cells), header)
        quarters = table(["", "2026", "2025"], [["", "Q3", "Q2", "Q1", "Q4"], ["Revenue", "911", "940", "884", "956"]])
        self.assertEqual(prr.read_unanchored(quarters), {})                                                          # BIPC
        months = ["", "Six months ended June 30,", "Year ended December 31,"]
        self.assertIsNone(self.revenue(["", "2026", "2025", "2024"], "7", "11", "9", above=months))

    def test_the_same_period_one_year_apart_is_read_in_either_order(self):
        self.assertEqual(self.revenue(["", "Q3 2026", "Q3 2025", "9M 2026", "9M 2025"], "57.5", "47.0", "155.2", "108.7"),
                         (57.5, 47.0))                                                                               # SHIP
        months = ["", "September 30,", "September 30,", "September 30,", "September 30,"]
        self.assertEqual(self.revenue(["", "2025", "2026", "2025", "2026"], "82", "98", "237", "272", above=months),
                         (98.0, 82.0))                                                                               # TUYA
        self.assertEqual(self.revenue(["", "09/30/2026", "09/30/2025"], "27", "21"), (27.0, 21.0))                   # INTR

    def test_different_periods_said_in_words_are_never_compared(self):  # finding 5
        for above in (["", "First quarter", "Fourth quarter"], ["", "Three months ended", "Year ended"]):
            self.assertIsNone(self.revenue(["", "2026", "2025"], "130", "112", above=above), above)
        self.assertEqual(self.revenue(["", "2026", "2025", "2026", "2025"], "130", "112", "350", "300",
                                      above=["", "Three months ended", "Nine months ended"]), (130.0, 112.0))

    def test_an_empty_note_cell_does_not_cost_a_figure(self):
        header = ["", "Note", "Q3 2026", "Q3 2025", "9M 2026", "9M 2025"]
        self.assertEqual(self.revenue(header, "45", "30", "120", "90"), (45.0, 30.0))
        self.assertEqual(self.revenue(header, "7", "45", "30", "120", "90"), (45.0, 30.0))

    def test_a_note_beside_a_change_in_money(self):  # second review, finding 2
        header = ["", "Notes", "2026", "2025", "Variance"]
        self.assertEqual(self.revenue(header, "4,512", "3,000", "1,512"), (4512.0, 3000.0))        # the note is empty
        self.assertEqual(self.revenue(header, "4", "4,512", "3,000", "1,512"), (4512.0, 3000.0))
        self.assertIsNone(self.revenue(header, "45", "30", "15"))                                  # a note, or a figure?
        self.assertIsNone(self.revenue(header, "45.5", "30.0", "15.5"))                            # a note may be "18.1"
        percent = ["", "Note", "2026", "2025", "Change %"]
        self.assertEqual(self.revenue(percent, "45", "30", "50%"), (45.0, 30.0))
        self.assertEqual(self.revenue(percent, "4", "45", "30", "50%"), (45.0, 30.0))
        self.assertIsNone(self.revenue(percent, "18.1", "45.0", "30.0", "50%"))                    # third review, R1
        self.assertIsNone(self.revenue(header, "18.1", "45.0", "30.0", "15.0"))
        self.assertIsNone(self.revenue(header[:4], "18.1", "45.0", "30.0"))
        self.assertEqual(self.revenue(header[:4], "4", "45", "30"), (45.0, 30.0))
        self.assertIsNone(self.revenue(header[:4], "4,512", "3,000", "2,000"))

    def test_a_column_between_the_years_is_not_a_year(self):  # third review, R2 to R4
        between = ["", "2026", "Change", "2025"]
        self.assertIsNone(self.revenue(between, "130.0", "60.0", "70.0"))
        self.assertEqual(self.revenue(between, "130.0", "86%", "70.0"), (130.0, 70.0))
        self.assertIsNone(self.revenue(["Three months", *between[1:]], "130.0", "60.0", "70.0"))
        self.assertIsNone(self.revenue(["", "2026", "2025", "Change"], "130", "125", "100", "30%"))  # one figure too many
        for unit in (["", "EUR", "US$", "EUR", "US$"], ["2026 results", "US$", "US$", "US$", "US$"],
                     ["(in millions)", "Amount", "%", "Amount", "%"], ["(in millions)", "Actual", "Change", "Actual", "Change"]):
            html = table(["", "2026", "2025"], [unit, ["Net income", "13.0", "11.0", "10.0", "9.0"]])
            self.assertEqual(prr.read_unanchored(html), {}, unit)
        printed = table(["", "2026", "2025"], [["", "Amount", "%", "Amount", "%"], ["Net income", "13.0", "11%", "10.0", "9%"]])
        self.assertEqual(prr.read_unanchored(printed)["net_income"]["prior"], 10.0)
        first = table(["", "2025", "2026"], [["", "EUR", "US$", "EUR", "US$"], ["Revenue", "100", "110", "130", "143"]])
        self.assertEqual(prr.read_tables(first, {"revenue": anchor(100e6)}), {})

    def test_the_length_of_the_period_is_kept(self):
        for period, months in (("Six months ended June 30,", 6), ("Three months ended June 30,", 3), ("", None)):
            page = table(["", "2026", "2025"], [[period or "x"], ["Revenue", "130", "100"]])
            self.assertEqual(prr.read_unanchored(page)["revenue"]["months"], months)

    def test_a_revenue_printed_too_coarsely(self):
        self.assertIsNone(self.revenue(["", "2026", "2025"], "3", "2"))
        self.assertEqual(self.revenue(["", "2026", "2025"], "3.1", "2.0"), (3.1, 2.0))

    def test_a_named_segment_beside_an_unnamed_whole(self):
        part = table(["", "Q3 2026", "Q3 2025"], [["Revenue", "40", "25"]])
        whole = table(["", "2026", "2025"], [["Revenue", "130", "100"]])
        self.assertEqual(prr.read_unanchored(part + whole), {})
        same = table(["", "2026", "2025"], [["Revenue", "40.2", "25.1"]])
        self.assertEqual(prr.read_unanchored(part + same)["revenue"]["current"], 40.2)

    def test_a_segment_before_the_whole_and_a_longer_period(self):
        def page(*tables: tuple[str, str, str]) -> str:
            return "".join(table(["", f"{p} 2026", f"{p} 2025"], [["Revenue", a, b]]) for p, a, b in tables)
        self.assertEqual(prr.read_unanchored(page(("Q3", "40", "25"), ("Q3", "130", "100"))), {})
        for order in ((("Q3", "130", "100"), ("9M", "300", "290")), (("9M", "300", "290"), ("Q3", "130", "100"))):
            self.assertEqual(prr.read_unanchored(page(*order))["revenue"]["current"], 130.0)
        self.assertEqual(prr.read_unanchored(page(("Q3", "130", "100"), ("Q3", "130,400", "100,200")))["revenue"]["current"],
                         130_400.0)  # the same figure in another unit: the finer one

    def test_a_dash_a_negative_revenue_and_a_note_number(self):
        self.assertIsNone(self.revenue(["", "Q3 2026", "Q3 2025", "YTD 2026"], "41", "-", "67"))                     # NFGC
        self.assertIsNone(self.revenue(["", "2026", "2025"], "(84)", "(122)"))
        self.assertEqual(self.revenue(["", "2026", "2025", "%"], "162", "94", "72", "%"), (162.0, 94.0))             # KEN
        self.assertEqual(self.revenue(["", "Notes", "2026", "2025"], "18", "30", "25"), (30.0, 25.0))
        self.assertEqual(self.revenue(["", "\u200b", "2026 $", "\u200b", "2025 $"], "\u200b", "30", "\u200b", "25"),
                         (30.0, 25.0))                                                                               # FSM

    def test_a_6k_without_items_is_read_by_its_exhibit(self):
        pages = {"https://www.sec.gov/Archives/edgar/data/9/b1/b-1-index.htm":
                 '<table class="tableFile"><tr><td>1</td><td>x</td><td><a href="/h.htm">h</a></td>'
                 '<td>EX-99.1</td></tr></table>',
                 "https://www.sec.gov/h.htm": table(["", "2026", "2025"], [["Revenue", "11,151", "4,825"]])}
        conn = sqlite3.connect(":memory:")
        done = prr.update(conn, [("b-1", "LAES", "9", "2026-09-11", "6-K")], pages.__getitem__)
        self.assertEqual(done[0]["numbers"]["revenue"]["anchored"], False)


class UpdateTests(unittest.TestCase):
    def test_only_results_8ks_are_read_and_each_once(self):
        pages = {"https://www.sec.gov/Archives/edgar/data/1/a1/a-1-index.htm":
                 '<div class="formGrouping">Item 2.02</div><table class="tableFile"><tr><td>1</td><td>x</td>'
                 '<td><a href="/e.htm">e</a></td><td>EX-99.1</td></tr></table>',
                 "https://www.sec.gov/e.htm": table(["", "2026", "2025"], [["Revenue", "12,874", "11,510"]]),
                 "https://www.sec.gov/Archives/edgar/data/1/a2/a-2-index.htm": '<div class="formGrouping">Item 5.02</div>'}
        conn = sqlite3.connect(":memory:")
        items = [("a-1", "AAA", "1", "2026-10-20"), ("a-2", "AAA", "1", "2026-10-19")]
        done = prr.update(conn, items, pages.__getitem__, anchors=lambda cik, filed: ANCHORS)
        self.assertEqual([d["accession"] for d in done], ["a-1"])
        self.assertEqual(dict(conn.execute("SELECT accession, status FROM press_release").fetchall()),
                         {"a-1": "read", "a-2": "not_results"})
        self.assertEqual(prr.update(conn, items, pages.__getitem__, anchors=lambda cik, filed: ANCHORS), [])

    def test_a_second_exhibit_is_opened_only_for_an_8k_whose_first_gives_nothing(self):
        good = table(["", "2026", "2025"], [["Revenue", "12,874", "11,510"]])
        folder = "https://www.sec.gov/Archives/edgar/data/1/a1/a-1-index.htm"
        for form, first, opened in (("8-K", "<p>words</p>", ["/e1.htm", "/e2.htm"]), ("8-K", good, ["/e1.htm"]),
                                    ("6-K", "<p>words</p>", ["/e1.htm"])):
            pages = {folder: index_page("EX-99.1", "EX-99.2", "EX-99.3", items="Item 2.02" if form == "8-K" else ""),
                     "https://www.sec.gov/e1.htm": first, "https://www.sec.gov/e2.htm": good}
            seen: list[str] = []
            prr.update(sqlite3.connect(":memory:"), [("a-1", "AAA", "1", "2026-10-20", form)],
                       lambda url, pages=pages, seen=seen: (seen.append(url), pages[url])[1],
                       anchors=lambda cik, filed: ANCHORS)
            self.assertEqual([u.removeprefix("https://www.sec.gov") for u in seen[1:]], opened, form)


OLD_SCHEMA = ("CREATE TABLE press_release (accession TEXT PRIMARY KEY, ticker TEXT NOT NULL, cik TEXT NOT NULL,"
              " filed TEXT NOT NULL, items TEXT, exhibit_url TEXT, numbers_json TEXT, status TEXT NOT NULL,"
              " recorded_at TEXT NOT NULL)")
WRONG = {"revenue": {"current": 12_560e6, "prior": 11_510e6, "row": "Revenue | 12,874 | 12,560 | 11,510"}}


class RereadTests(unittest.TestCase):
    """The readings of the first reader are read once more; nothing stored is lost."""

    GOOD = table(["", "2026", "2025"], [["Revenue", "12,874", "11,510"]])

    def old_db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(":memory:")
        conn.execute(OLD_SCHEMA)
        conn.executemany("INSERT INTO press_release VALUES (?,?,?,?,?,?,?,?,'2026-11-01')", [
            ("a-1", "AAA", "1", "2026-10-20", "2.02", "https://www.sec.gov/one.htm", json.dumps(WRONG), "read"),
            ("a-2", "BBB", "2", "2026-10-21", "2.02", None, "{}", "no_exhibit"),
            ("a-3", "CCC", "3", "2026-10-22", "5.02", None, "{}", "not_results")])
        return conn

    def pages(self) -> dict[str, str]:
        return {"https://www.sec.gov/one.htm": self.GOOD, "https://www.sec.gov/e1.htm": self.GOOD,
                "https://www.sec.gov/Archives/edgar/data/2/a2/a-2-index.htm": index_page("EX-99")}

    def rows(self, conn: sqlite3.Connection) -> dict[str, tuple]:
        return {r[0]: r[1:] for r in conn.execute(
            "SELECT accession, status, numbers_json, previous_json, recorded_at, reader_version FROM press_release")}

    def test_old_readings_are_corrected_newest_first_and_the_first_reading_is_kept(self):
        conn = self.old_db()
        used = prr.reread(conn, self.pages().__getitem__, 400, lambda cik, filed: ANCHORS)
        rows = self.rows(conn)
        self.assertEqual(used, 3)
        self.assertEqual(json.loads(rows["a-1"][1])["revenue"]["current"], 12_874e6)
        self.assertEqual((json.loads(rows["a-1"][2]), rows["a-1"][3]), (WRONG, "2026-11-01"))
        self.assertEqual((rows["a-2"][0], rows["a-3"][0]), ("read", "not_results"))
        self.assertEqual(prr.reread(conn, self.pages().__getitem__, 400, lambda cik, filed: ANCHORS), 0)

    def test_a_new_reading_is_compared_again_with_the_same_companyfacts(self):
        conn = self.old_db()
        prr.schema(conn)
        conn.execute("UPDATE press_release SET facts_mtime=123.0")
        prr.reread(conn, self.pages().__getitem__, 400, lambda cik, filed: ANCHORS)
        self.assertEqual(dict(conn.execute("SELECT accession, facts_mtime FROM press_release")),
                         {"a-1": None, "a-2": None, "a-3": 123.0})

    def test_a_foreign_release_is_read_again_as_a_foreign_one(self):
        conn = self.old_db()
        conn.execute("DELETE FROM press_release")
        conn.execute("INSERT INTO press_release VALUES ('f-1','LAES','9','2026-09-11','','https://www.sec.gov/f.htm','{}',"
                     "'read','2026-11-01')")
        page = table(["", "H1 2026", "H1 2025"], [["Revenue", "11,151", "4,825"]])
        prr.reread(conn, {"https://www.sec.gov/f.htm": page}.__getitem__, 400, lambda cik, filed: {})
        status, numbers = self.rows(conn)["f-1"][:2]
        self.assertEqual((status, json.loads(numbers)["revenue"]["current"]), ("read", 11_151.0))
        conn.execute("UPDATE press_release SET reader_version=1")
        prr.reread(conn, {"https://www.sec.gov/f.htm": "<p>words</p>"}.__getitem__, 400, lambda cik, filed: {})
        row = self.rows(conn)["f-1"]
        self.assertEqual((row[0], row[1], row[2]), ("no_results_table", "{}", "{}"))  # still the first reading

    def test_pages_that_never_open_go_to_the_end_of_the_queue(self):
        conn = self.old_db()
        conn.executemany("INSERT INTO press_release VALUES (?,'ZZZ','1','2026-12-01','2.02','https://www.sec.gov/x.htm','{}',"
                         "'no_anchored_figure','2026-11-01')", [(f"z-{i}",) for i in range(prr.FAILURES_IN_A_ROW)])
        self.assertEqual(prr.reread(conn, self.pages().__getitem__, 400, lambda cik, filed: ANCHORS), 0)
        self.assertEqual(prr.reread(conn, self.pages().__getitem__, 400, lambda cik, filed: ANCHORS), 3)

    def test_the_page_limit_holds_and_a_failed_page_changes_nothing(self):
        conn = self.old_db()
        self.assertEqual(prr.reread(conn, self.pages().__getitem__, 2, lambda cik, filed: ANCHORS), 2)
        self.assertEqual([self.rows(conn)[a][4] for a in ("a-1", "a-2")], [None, prr.READER_VERSION])
        broken = self.old_db()
        prr.reread(broken, {}.__getitem__, 400, lambda cik, filed: ANCHORS)
        self.assertEqual(self.rows(broken)["a-1"][:3], ("read", json.dumps(WRONG), None))

    def test_a_dead_connection_stops_the_rereading(self):
        conn = self.old_db()
        conn.executemany("INSERT INTO press_release VALUES (?,?,'1','2026-10-19','2.02','https://www.sec.gov/x.htm','{}',"
                         "'no_anchored_figure','2026-11-01')", [(f"z-{i}", "ZZZ") for i in range(50)])
        calls: list[str] = []
        prr.reread(conn, lambda url: (calls.append(url), {}[url])[1], 400, lambda cik, filed: ANCHORS)
        self.assertEqual(len(calls), prr.FAILURES_IN_A_ROW)
        some = self.old_db()  # a page that opens starts the count again
        some.executemany("INSERT INTO press_release VALUES (?,'ZZZ','1',?,'2.02',?,'{}','no_anchored_figure','2026-11-01')",
                         [(f"z-{i}", f"2026-12-{28 - i}", f"https://www.sec.gov/{'one' if i % 4 == 3 else 'x'}.htm")
                          for i in range(12)])
        self.assertEqual(prr.reread(some, self.pages().__getitem__, 400, lambda cik, filed: ANCHORS), 6)

    def test_new_filings_use_the_page_limit_before_old_ones(self):
        conn = self.old_db()
        prr.schema(conn)
        pages = {**self.pages(), "https://www.sec.gov/Archives/edgar/data/9/b1/b-1-index.htm": index_page("EX-99.1")}
        read, used = prr.night(conn, [("b-1", "NEW", "9", "2026-12-20", "8-K")], pages.__getitem__, 2,
                               lambda cik, filed: ANCHORS)
        self.assertEqual(([d["ticker"] for d in read], used), (["NEW"], 2))
        self.assertIsNone(self.rows(conn)["a-1"][4])
        self.assertEqual(prr.night(conn, [], pages.__getitem__, 400, lambda cik, filed: ANCHORS), ([], 3))
        self.assertEqual(self.rows(conn)["a-1"][4], prr.READER_VERSION)

    def test_the_journal_event_is_corrected_and_never_disappears(self):
        import earnings_journal as ej

        conn = self.old_db()
        ej.schema(conn)
        conn.execute("INSERT INTO earnings_event VALUES ('a-1','AAA','1','8-K 2.02','2026-10-20',NULL,'press_release',"
                     "?,?,NULL,1.5,2.5,3.5,'2026-11-01',1)", (json.dumps(WRONG), json.dumps(prr.press_tags(WRONG))))
        prr.reread(conn, self.pages().__getitem__, 1, lambda cik, filed: ANCHORS)  # a-2's index only: a-1 still old
        prr.reread(conn, self.pages().__getitem__, 400, lambda cik, filed: ANCHORS)
        self.assertEqual(prr.refresh_events(conn), 1)
        tags, drift = conn.execute("SELECT tags_json, drift5_pct FROM earnings_event").fetchone()
        self.assertEqual((json.loads(tags)["pr_revenue_growth"], drift), ("10..25%", 2.5))
        conn.execute("UPDATE press_release SET status='no_anchored_figure', numbers_json='{}'")
        prr.refresh_events(conn)
        row = conn.execute("SELECT results_json, tags_json FROM earnings_event").fetchone()
        self.assertEqual((row[0], json.loads(row[1])), ("{}", prr.press_tags({})))

    def test_pending_figures_are_confirmed_when_the_10q_arrives_and_counted(self):
        conn = self.old_db()
        prr.reread(conn, self.pages().__getitem__, 400, lambda cik, filed: ANCHORS)
        none = {"compared": 0, "right": 0, "right_pct": None}
        self.assertEqual(prr.accuracy(conn), {"new": none, "read_again": none})
        with tempfile.TemporaryDirectory() as folder:
            def write(value: float) -> None:
                raw = facts(Revenues=[fact("2026-07-01", "2026-09-30", value, "2026-11-05")])
                (Path(folder) / "CIK0000000001.json.gz").write_bytes(gzip.compress(json.dumps(raw).encode()))
            write(12_874e6)
            store = Path(folder) / "CIK0000000001.json.gz"
            good = store.read_bytes()
            store.write_bytes(good[:20] + b"\x00\xff\x00" + good[23:])  # damaged: said, and the night goes on
            self.assertEqual(prr.confirm_pending(conn, Path(folder)), 0)
            write(12_874e6)
            conn.execute("UPDATE press_release SET facts_mtime=? WHERE accession='a-1'", (store.stat().st_mtime,))
            self.assertEqual(prr.confirm_pending(conn, Path(folder)), 0)  # the same file was already looked at
            conn.execute("UPDATE press_release SET facts_mtime=NULL")
            self.assertEqual(prr.confirm_pending(conn, Path(folder)), 1)
        # the readings the reader was corrected on are counted apart from the new ones
        self.assertEqual(prr.accuracy(conn), {"new": none, "read_again": {"compared": 1, "right": 1, "right_pct": 100.0}})
        conn.execute("UPDATE press_release SET reread_at=NULL")
        self.assertEqual(prr.accuracy(conn)["new"]["compared"], 1)


class RegistryTests(unittest.TestCase):
    def test_every_provider_adds_its_tags_and_unknown_stays_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "output"
            out.mkdir()
            (out / "periodic_results_latest.json").write_text(json.dumps({"companies": {"AAA": {"tags": {
                "revenue_trend": "accelerating", "cash_runway_months": 8.0}}}}), encoding="utf-8")
            (Path(folder) / "data").mkdir()
            conn = sqlite3.connect(Path(folder) / "data" / "earnings_journal.db")
            conn.execute("CREATE TABLE earnings_event (ticker TEXT, filed TEXT, form TEXT, tags_json TEXT)")
            conn.execute("INSERT INTO earnings_event VALUES ('AAA', '2026-10-20', '8-K 2.02', ?)",
                         (json.dumps({"pr_revenue_growth": ">=25%", "pr_profit": "profit"}),))
            conn.commit()
            conn.close()
            tags = fr.load(out)("AAA", date(2026, 10, 21))
            self.assertEqual((tags["results_revenue_trend"], tags["results_runway"], tags["results_dilution"]),
                             ("accelerating", "<12m", "unknown"))
            self.assertEqual((tags["results_this_week"], tags["pr_revenue_growth"]), ("yes", ">=25%"))
            self.assertEqual(fr.load(out)("BBB", date(2026, 10, 21))["results_this_week"], "no")


if __name__ == "__main__":
    unittest.main()
