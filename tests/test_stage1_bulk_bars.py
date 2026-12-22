"""Bulk daily bars for Babis: the same bars as one request per symbol, many symbols at a time (owner 2026-12-16)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from urllib import error, parse

import stage1_bulk_bars as sb
from tools import bulk_bars_trial as trial
import us_equity_monitor as monitor

NIGHT = datetime(2026, 12, 15, 22, 50, tzinfo=timezone.utc)  # 17:50 New York, after the close of the 15th
CFG = {"market_data": {"provider_priority": ["alpaca", "yfinance"], "alpaca_feed": "iex", "adjustment": "raw",
                       "bars_limit": 10000}}


def bars(count: int, price: float = 10.0) -> list[dict]:
    first = datetime(2026, 12, 15, 5, tzinfo=timezone.utc) - timedelta(days=count - 1)
    return [{"t": (first + timedelta(days=i)).strftime("%Y-%m-%dT%H:%M:%SZ"), "o": price, "h": price + 1, "l": price - 1,
             "c": price + (count - i) / 100, "v": 1000 + count - i, "n": 5, "vw": price} for i in range(count)]


class Provider:
    """The bars endpoint: sorted symbols, pages of ``page`` bars that cut through a symbol, 400 for a bad symbol."""

    def __init__(self, data: dict[str, list[dict]], page: int = 10, bad: tuple[str, ...] = ()) -> None:
        self.data, self.page, self.bad, self.calls, self.fail = data, page, bad, [], []

    def __call__(self, url: str, headers: dict[str, str] | None = None) -> dict:
        query = {k: v[0] for k, v in parse.parse_qs(parse.urlparse(url).query).items()}
        self.calls.append(query)
        if self.fail and (problem := self.fail.pop(0)):
            raise problem
        symbols = query["symbols"].split(",")
        if set(symbols) & set(self.bad):
            raise http(400)
        flat = [(s, b) for s in sorted(symbols) for b in self.data.get(s, [])]
        start = int(query.get("page_token", 0))
        out: dict[str, list[dict]] = {}
        for symbol, bar in flat[start:start + self.page]:
            out.setdefault(symbol, []).append(bar)
        more = start + self.page < len(flat)
        return {"bars": out, "next_page_token": str(start + self.page) if more else None}


def http(code: int) -> error.HTTPError:
    return error.HTTPError("https://data", code, "problem", {}, io.BytesIO(b""))


class Limiter:
    def __init__(self) -> None:
        self.results, self.blocked, self.waited = [], 0, []

    def permit(self, provider, *, max_interval_wait_seconds=0.0):
        if self.blocked:
            self.blocked -= 1
            return mock.Mock(permitted=False, reason_code="rate_limited",
                             next_eligible_at=(NIGHT + timedelta(seconds=900)).isoformat())
        return mock.Mock(permitted=True)

    def record_result(self, provider, status):
        self.results.append(status)
        if status == "rate_limited":
            self.blocked = 1


class BulkCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Path(folder.name) / "bars.sqlite3"
        self.limiter = Limiter()
        self.slept: list[float] = []
        patcher = mock.patch.dict("os.environ", {"ALPACA_API_KEY_ID": "k", "ALPACA_API_SECRET_KEY": "s"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def collect(self, provider: Provider, symbols: list[str], **kwargs) -> dict:
        return sb.collect(symbols, CFG["market_data"], 420, self.store, fetch=provider, limiter=self.limiter,
                          now=lambda: NIGHT, sleeper=self.slept.append, **kwargs)

    def open(self, now: datetime = NIGHT + timedelta(hours=3), cfg: dict = CFG, lookback: int = 420):
        return sb.BulkBars.open(self.store, cfg["market_data"], lookback, now=now)


class CollectTests(BulkCase):
    def test_every_symbol_gets_all_its_bars_over_the_pages(self) -> None:
        data = {"AAA": bars(7), "BBB": bars(25, 20.0), "CCC": bars(3, 30.0)}
        report = self.collect(Provider(data), ["CCC", "AAA", "BBB", "NONE"])
        store = self.open()
        self.assertEqual({s: store.rows(s) for s in data}, data)
        self.assertIsNone(store.rows("NONE"))
        self.assertEqual((report["status"], report["symbols"], report["with_bars"], report["requests"]), ("complete", 4, 3, 4))

    def test_the_request_is_the_one_of_the_single_path_with_more_symbols(self) -> None:
        provider = Provider({"AAA": bars(3)})
        self.collect(provider, ["AAA", "BBB"])
        with mock.patch.object(monitor, "utc_today", return_value=NIGHT), \
                mock.patch.object(monitor, "fetch_json_url", side_effect=lambda url, headers: provider(url)):
            monitor.fetch_history_alpaca("AAA", 420, CFG["market_data"])
        bulk, single = provider.calls
        self.assertEqual({**bulk, "symbols": "AAA"}, single)
        self.assertEqual(bulk["symbols"], "AAA,BBB")

    def test_a_symbol_the_provider_refuses_does_not_cost_the_others_their_bars(self) -> None:
        data = {s: bars(4) for s in ("AAA", "BBB", "CCC", "DDD")}
        report = self.collect(Provider(data, bad=("CCC",)), list(data))
        store = self.open()
        self.assertEqual([s for s in data if store.rows(s) is None], ["CCC"])
        self.assertEqual(report["refused"], ["CCC"])

    def test_a_page_that_fails_twice_drops_the_whole_batch_never_half_a_symbol(self) -> None:
        provider = Provider({"AAA": bars(25), "BBB": bars(4)})
        provider.fail = [None, http(500), TimeoutError("slow")]
        report = self.collect(provider, ["AAA", "BBB"], batch=1)
        store = self.open()
        self.assertIsNone(store.rows("AAA"))
        self.assertEqual(store.rows("BBB"), bars(4))
        self.assertEqual((report["status"], report["failed"]), ("partial", ["AAA"]))

    def test_one_failed_request_is_asked_again(self) -> None:
        provider = Provider({"AAA": bars(4)})
        provider.fail = [http(502)]
        self.assertEqual(self.collect(provider, ["AAA"])["status"], "complete")
        self.assertEqual(self.open().rows("AAA"), bars(4))

    def test_after_a_429_it_stops_and_ends_only_when_the_block_is_over(self) -> None:
        # otherwise Babis would start while the provider is blocked and take other providers' prices for its first names
        provider = Provider({"AAA": bars(4), "BBB": bars(4)})
        provider.fail = [None, http(429)]
        report = self.collect(provider, ["AAA", "BBB"], batch=1)
        self.assertEqual((report["status"], report["not_asked"]), ("rate_limited", ["BBB"]))
        self.assertEqual(self.open().rows("AAA"), bars(4))
        self.assertIn("rate_limited", self.limiter.results)
        self.assertGreaterEqual(sum(self.slept), 900)

    def test_a_provider_that_does_not_answer_is_left_after_three_batches(self) -> None:
        """Code review 2026-12-16: 57 batches asked twice with a 60 s limit would hold Babis back for two hours."""
        provider = mock.Mock(side_effect=TimeoutError("slow"))
        report = self.collect(provider, [f"S{i}" for i in range(8)], batch=1)
        self.assertEqual(provider.call_count, 6)
        self.assertEqual((report["status"], report["stopped"]), ("empty", "provider_not_answering"))  # nothing stored
        self.assertEqual((len(report["failed"]), len(report["not_asked"])), (3, 5))

    def test_failures_that_are_not_in_a_row_do_not_stop_it(self) -> None:
        provider = Provider({f"S{i}": bars(2) for i in range(6)})
        bad = [http(500), http(500)]
        provider.fail = [*bad, *bad, None, *bad, *bad, None]
        report = self.collect(provider, list(provider.data), batch=1)
        self.assertEqual((len(report["failed"]), report["with_bars"], report["stopped"]), (4, 2, None))

    def test_a_provider_that_refuses_everything_is_left(self) -> None:
        """A 400 that is about the request, not about a symbol: halving every batch asked ~11,000 times, for hours, and
        the night was called complete (code review 2026-12-16)."""
        provider = Provider({}, bad=tuple(f"S{i:03}" for i in range(300)))
        report = self.collect(provider, list(provider.bad))
        self.assertEqual((report["status"], report["stopped"]), ("empty", "every_request_refused"))  # nothing stored
        self.assertLess(report["requests"], 40)
        self.assertEqual(len(report["refused"]) + len(report["not_asked"]), 300)

    def test_a_provider_that_repeats_a_page_for_ever_is_left(self) -> None:
        endless = lambda url, headers=None: {"bars": {"AAA": bars(1)}, "next_page_token": "same"}  # noqa: E731
        report = self.collect(endless, ["AAA"])
        self.assertEqual(report["failed"], ["AAA"])

    def test_last_nights_bars_stay_until_the_new_ones_are_complete(self) -> None:
        self.collect(Provider({"AAA": bars(4)}), ["AAA"])
        with self.assertRaises(KeyboardInterrupt):
            self.collect(mock.Mock(side_effect=KeyboardInterrupt), ["AAA"])
        self.assertEqual(self.open().rows("AAA"), bars(4))


class BrokenAnswerTests(BulkCase):
    """Debug 2026-12-16: one broken answer ended the step and every symbol already collected was lost."""

    def test_a_broken_answer_loses_only_its_own_batch(self) -> None:
        import http.client
        for problem in (http.client.IncompleteRead(b"x"), http.client.BadStatusLine("x"), "list", "unasked"):
            with self.subTest(str(type(problem).__name__) if not isinstance(problem, str) else problem):
                data = {"AAA": bars(4), "BBB": bars(4), "CCC": bars(4)}
                provider = Provider(data, page=1000)
                real = provider.__call__

                def answer(url, headers=None, problem=problem, real=real):
                    page = real(url, headers)
                    if "BBB" not in page["bars"]:
                        return page
                    if problem == "list":
                        return [page]
                    if problem == "unasked":
                        return {**page, "bars": {**page["bars"], "AAA": bars(2)}}
                    raise problem

                self.assertEqual(self.collect(answer, list(data), batch=1)["status"],
                                 "complete" if problem == "unasked" else "partial")
                store = self.open()
                self.assertEqual((store.rows("AAA"), store.rows("CCC")), (bars(4), bars(4)))
                expect_bbb = bars(4) if problem == "unasked" else None
                self.assertEqual(store.rows("BBB"), expect_bbb)

    def test_nothing_stored_is_never_complete(self) -> None:
        report = self.collect(lambda url, headers=None: {"bars": None, "next_page_token": None}, ["AAA", "BBB"])
        self.assertEqual((report["status"], report["with_bars"]), ("empty", 0))

    def test_a_store_held_open_at_the_end_is_tried_again_then_reported(self) -> None:
        self.collect(Provider({"AAA": bars(4)}), ["AAA"])
        with mock.patch.object(sb.os, "replace", side_effect=[PermissionError("held"), None]) as replace:
            self.assertEqual(self.collect(Provider({"AAA": bars(5)}), ["AAA"])["status"], "complete")
        self.assertEqual(replace.call_count, 2)
        with mock.patch.object(sb.os, "replace", side_effect=PermissionError("held")):
            with self.assertRaises(PermissionError):
                self.collect(Provider({"AAA": bars(5)}), ["AAA"])

    def test_a_crash_still_writes_a_failed_report(self) -> None:
        config, report = self.store.parent / "config.json", self.store.parent / "report.json"
        config.write_text(json.dumps({"pipeline": {"stage1_bulk_bars": "shadow"}, "data_sources": CFG,
                                      "scan": {"lookback_days": 420}}), encoding="utf-8")
        routes = self.store.parent / "routes.json"
        routes.write_text(json.dumps({"routes": [{"ticker": "AAA"}]}), encoding="utf-8")
        with mock.patch.object(sb, "REPORT", report), mock.patch.object(sb, "ROUTES", routes), \
                mock.patch.object(sb, "collect", side_effect=RuntimeError("disk")), \
                mock.patch("research_workflow_orchestrator.load_env"), mock.patch("provider_rate_limiter.SharedProviderRateLimiter"):
            self.assertEqual(sb.main(["--config", str(config)]), 1)
        self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["status"], "failed")

    def test_a_store_locked_while_babis_reads_is_left_after_the_first_wait(self) -> None:
        self.collect(Provider({"AAA": bars(8), "BBB": bars(8)}), ["AAA", "BBB"])
        store = self.open()
        with mock.patch.object(sb.sqlite3, "connect", side_effect=sb.sqlite3.OperationalError("database is locked")) as opened:
            self.assertIsNone(store.history("AAA"))
            self.assertIsNone(store.history("BBB"))
        self.assertEqual(opened.call_count, 1)


class UseTests(BulkCase):
    def test_bars_of_another_session_or_other_settings_are_not_used(self) -> None:
        self.collect(Provider({"AAA": bars(4)}), ["AAA"])
        self.assertIsNotNone(self.open())
        self.assertIsNone(self.open(now=NIGHT + timedelta(days=1)))
        self.assertIsNone(self.open(lookback=100))
        self.assertIsNone(self.open(cfg={"market_data": {**CFG["market_data"], "alpaca_feed": "sip"}}))
        self.store.write_bytes(b"damaged")
        self.assertIsNone(self.open())

    def test_bars_asked_while_the_market_was_open_are_not_used(self) -> None:
        """A run by day, or a resumed one: the last bar was still moving when it was asked (code review 2026-12-16)."""
        eastern = sb.trading_clock.EASTERN
        for asked, later, usable in (((2026, 12, 15, 11, 0), (2026, 12, 15, 15, 30), False),
                                     ((2026, 12, 15, 8, 0), (2026, 12, 15, 9, 0), True),
                                     ((2026, 12, 24, 12, 59), (2026, 12, 24, 12, 59), False),  # early close at 13:00
                                     ((2026, 12, 24, 13, 5), (2026, 12, 24, 17, 30), True),
                                     ((2026, 12, 25, 12, 0), (2026, 12, 25, 17, 30), True)):  # holiday
            with self.subTest(asked=asked):
                moment = datetime(*asked, tzinfo=eastern).astimezone(timezone.utc)
                sb.collect(["AAA"], CFG["market_data"], 420, self.store, fetch=Provider({"AAA": bars(4)}),
                           limiter=self.limiter, now=lambda m=moment: m, sleeper=self.slept.append)
                self.assertEqual(self.open(now=datetime(*later, tzinfo=eastern)) is not None, usable)

    def test_rows_of_an_unexpected_shape_send_the_symbol_to_the_single_request(self) -> None:
        self.collect(Provider({"AAA": bars(8)}), ["AAA"])
        with mock.patch.object(sb.BulkBars, "rows", return_value=[1, 2]):
            self.assertIsNone(self.open().history("AAA"))
        with mock.patch.object(monitor, "history_from_ohlc_rows", side_effect=TypeError("shape")):
            self.assertIsNone(self.open().history("AAA"))

    def history(self, bulk, minimum: int = 5, single=None):
        with mock.patch.object(monitor, "fetch_history_alpaca", side_effect=single or AssertionError("asked again")) as asked, \
                mock.patch.object(monitor, "fetch_history_yfinance", return_value=monitor.history_from_ohlc_rows(
                    bars(30), "t", "o", "h", "l", "c", "v")):
            return (*monitor.fetch_history_with_routing("AAA", 420, CFG, min_history_days=minimum, bulk_bars=bulk), asked)

    def test_babis_gets_the_same_history_without_a_request(self) -> None:
        self.collect(Provider({"AAA": bars(8)}), ["AAA"])
        history, provider, attempts, asked = self.history(self.open())
        expected = monitor.history_from_ohlc_rows(bars(8), "t", "o", "h", "l", "c", "v")
        self.assertTrue(history.equals(expected))
        self.assertEqual((provider, attempts[0]["status"], attempts[0]["source"]), ("alpaca", "success", "bulk"))
        asked.assert_not_called()

    def test_a_short_history_goes_to_the_next_provider_as_before(self) -> None:
        self.collect(Provider({"AAA": bars(3)}), ["AAA"])
        _, provider, attempts, asked = self.history(self.open())
        self.assertEqual((provider, attempts[0]["status"]), ("yfinance", "insufficient_result"))
        asked.assert_not_called()

    def test_a_symbol_without_bulk_bars_is_asked_as_before(self) -> None:
        self.collect(Provider({"BBB": bars(8)}), ["BBB"])
        expected = monitor.history_from_ohlc_rows(bars(9), "t", "o", "h", "l", "c", "v")
        history, provider, attempts, asked = self.history(self.open(), single=lambda *a: expected)
        self.assertEqual((len(history), provider), (9, "alpaca"))
        self.assertNotIn("source", attempts[0])
        asked.assert_called_once()


class ShadowTests(BulkCase):
    def compare(self, single: list[dict], bulk: list[dict]) -> dict:
        self.collect(Provider({"AAA": bulk}, page=1000), ["AAA"])
        shadow = sb.Shadow(self.open())
        with mock.patch.object(monitor, "fetch_history_alpaca",
                               return_value=monitor.history_from_ohlc_rows(single, "t", "o", "h", "l", "c", "v")):
            history, provider, _ = monitor.fetch_history_with_routing("AAA", 420, CFG, min_history_days=5, bulk_bars=shadow)
        self.assertEqual((len(history), provider), (len(single), "alpaca"))  # Babis works with today's path
        return shadow.report()

    def test_equal_bars_are_counted_as_identical(self) -> None:
        self.assertEqual(self.compare(bars(8), bars(8))["counts"],
                         {"compared": 1, "identical": 1, "window_start_only": 0, "last_bar_only": 0, "different": 0, "not_in_bulk": 0,
                          "not_compared": 0})

    def test_a_window_that_moved_by_a_day_is_told_apart(self) -> None:
        # the scan passes midnight UTC: the single request then starts one day later
        self.assertEqual(self.compare(bars(8), bars(9))["counts"]["window_start_only"], 1)

    def test_a_different_last_bar_and_an_older_difference_are_told_apart(self) -> None:
        changed = bars(8)
        changed[-1] = {**changed[-1], "v": 1}
        self.assertEqual(self.compare(bars(8), changed)["counts"]["last_bar_only"], 1)
        changed = bars(8)
        changed[2] = {**changed[2], "c": 99.0}
        report = self.compare(bars(8), changed)
        self.assertEqual(report["counts"]["different"], 1)
        self.assertEqual((report["examples"][0]["symbol"], report["examples"][0]["field"]), ("AAA", "Close"))

    def test_a_missing_last_session_is_a_difference(self) -> None:
        self.assertEqual(self.compare(bars(8), bars(8)[:-1])["counts"]["different"], 1)

    def test_a_comparison_that_fails_never_reaches_babis(self) -> None:
        with mock.patch.object(sb, "_difference", side_effect=RuntimeError("bug")):
            report = self.compare(bars(8), bars(8))  # asserts that Babis keeps the provider and its bars
        self.assertEqual(report["counts"]["not_compared"], 1)

    def test_a_report_that_cannot_be_written_does_not_stop_the_scan(self) -> None:
        self.collect(Provider({"AAA": bars(8)}), ["AAA"])
        folder = self.store.parent
        self.assertIn("not written", str(sb.Shadow(self.open()).write(path=folder, history=folder)))

    def test_a_symbol_missing_from_the_bulk_is_counted(self) -> None:
        self.collect(Provider({"BBB": bars(8)}), ["BBB"])
        shadow = sb.Shadow(self.open())
        shadow.compare("AAA", "AAA", monitor.history_from_ohlc_rows(bars(8), "t", "o", "h", "l", "c", "v"))
        self.assertEqual(shadow.report()["counts"]["not_in_bulk"], 1)


class TrialTests(BulkCase):
    def test_the_trial_asks_both_ways_and_counts_every_symbol_once(self) -> None:
        changed = bars(8)
        changed[2] = {**changed[2], "c": 99.0}
        provider = Provider({"AAA": bars(8), "BBB": bars(8), "ABC.PRD": bars(8)}, page=1000)
        singles = Provider({"AAA": bars(8), "BBB": changed, "ABC.PRD": bars(8)}, page=1000)

        def fetch(url, headers=None):
            return (provider if "%2C" in url else singles)(url)

        with mock.patch.object(monitor, "fetch_json_url", side_effect=fetch), \
                mock.patch.object(monitor, "utc_today", return_value=NIGHT):
            report = trial.run(["AAA", "BBB", "ABC$D", "NONE"], CFG["market_data"], 420, self.limiter, self.store)
        self.assertEqual(report["comparison"], {"identical": 2, "different": 1, "neither_has_bars": 1})
        self.assertEqual((report["bulk"]["requests"], report["single"]["requests"]), (1, 4))

    def test_the_sample_is_spread_and_holds_names_with_signs(self) -> None:
        names = [a + b for a in "ABCDEFGHIJ" for b in "ABCDEFGHIJ"] + ["A.B", "C$D", "E.F"]
        got = trial.sample(names, 20)
        self.assertEqual((len(got), len(set(got))), (20, 20))
        self.assertEqual(sum(not s.isalpha() for s in got), 2)
        self.assertEqual((got[0][0], got[-1][0]), ("A", "J"))


class SwitchTests(BulkCase):
    def test_the_symbols_are_those_babis_scans(self) -> None:
        routes = {"routes": [{"ticker": "AAA"}, {"ticker": "ETF", "defer_market_scan": True}, {"ticker": "BRK.B"}]}
        self.assertEqual(sb.scanned_symbols(routes), ["AAA", "BRK.B"])

    def test_off_is_the_default_and_unknown_words_are_off(self) -> None:
        for value, mode in ((None, "off"), ("off", "off"), ("shadow", "shadow"), ("ON", "on"), ("maybe", "off")):
            with self.subTest(value):
                config = {"pipeline": {} if value is None else {"stage1_bulk_bars": value}}
                self.assertEqual(sb.mode(config), mode)

    def test_for_babis_gives_nothing_the_shadow_or_the_bars(self) -> None:
        self.collect(Provider({"AAA": bars(8)}), ["AAA"])
        for value, kind in (("off", type(None)), ("shadow", sb.Shadow), ("on", sb.BulkBars)):
            with self.subTest(value):
                got = sb.for_babis({"pipeline": {"stage1_bulk_bars": value}}, CFG, 420, path=self.store,
                                   now=NIGHT + timedelta(hours=1))
                self.assertIs(type(got), kind)

    def test_the_step_does_nothing_while_the_switch_is_off(self) -> None:
        config = self.store.parent / "config.json"
        config.write_text(json.dumps({"pipeline": {}, "data_sources": CFG}), encoding="utf-8")
        with mock.patch.object(sb, "collect", side_effect=AssertionError("no request")):
            self.assertEqual(sb.main(["--config", str(config)]), 0)


if __name__ == "__main__":
    unittest.main()
