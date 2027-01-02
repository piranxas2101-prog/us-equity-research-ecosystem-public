"""The afternoon rehearsal (owner's yes 2026-12-16): the fake broker, and the guard that keeps every rehearsed program
away from Alpaca, the network and the live folder. The guard is tested in a process of its own, as it is used."""
from __future__ import annotations

from datetime import date, datetime
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from zoneinfo import ZoneInfo

from rehearsal.fake_broker import Broker, BrokerError, serve
from rehearsal.run import next_session

ROOT = Path(__file__).resolve().parents[1]
NY = ZoneInfo("America/New_York")


def ny(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=NY)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.now = ny("2026-12-16 10:00")
        self.broker = Broker(lambda: self.now, prices={"UP": 100.0, "DOWN": 50.0, "HELD": 20.0},
                             trends={"UP": 1, "DOWN": -1}, positions={"HELD": 5.0}, drops={"HELD": ("11:00", 0.3)})

    def buy(self, symbol="UP", **more):
        return self.broker.handle("POST", "/v2/orders", {}, {"symbol": symbol, "side": "buy", "type": "market",
                                                           "notional": "250.00", **more})


class BrokerTests(Case):
    def test_a_market_order_fills_in_the_session_and_becomes_a_position(self):
        order = self.buy()
        seen = self.broker.handle("GET", f"/v2/orders/{order['id']}", {}, None)
        self.assertEqual(seen["status"], "filled")
        position = self.broker.handle("GET", "/v2/positions/UP", {}, None)
        self.assertAlmostEqual(float(position["qty"]) * float(position["avg_entry_price"]), 250.0, places=3)

    def test_an_order_before_the_open_waits_for_it(self):
        self.now = ny("2026-12-16 09:04")
        order = self.broker.handle("DELETE", "/v2/positions/HELD", {}, None)
        self.assertEqual(order["status"], "accepted")
        self.assertEqual(len(self.broker.handle("GET", "/v2/orders", {"status": "open"}, None)), 1)
        self.now = ny("2026-12-16 09:31")
        self.assertEqual(self.broker.handle("GET", "/v2/positions", {}, None), [])

    def test_a_second_close_is_refused_like_alpaca_does(self):
        self.now = ny("2026-12-16 09:04")
        self.broker.handle("DELETE", "/v2/positions/HELD", {"qty": "5"}, None)
        with self.assertRaises(BrokerError) as refused:
            self.broker.handle("DELETE", "/v2/positions/HELD", {"qty": "5"}, None)
        self.assertEqual(refused.exception.code, 403)
        self.assertIn("held_for_orders", str(refused.exception))
        self.assertIn("40310000", str(refused.exception))

    def test_the_clock_knows_the_holiday_and_the_early_close(self):
        def is_open():
            return self.broker.handle("GET", "/v2/clock", {}, None)["is_open"]
        self.assertTrue(is_open())
        self.now = ny("2026-12-25 11:00")
        self.assertFalse(is_open())
        self.now = ny("2026-12-24 12:59")
        self.assertTrue(is_open())
        self.now = ny("2026-12-24 13:00")
        self.assertFalse(is_open())

    def test_a_planned_drop_shows_in_the_position(self):
        def loss():
            return float(self.broker.handle("GET", "/v2/positions", {}, None)[0]["unrealized_plpc"])
        self.assertGreater(loss(), -0.05)
        self.now = ny("2026-12-16 11:01")
        self.assertLess(loss(), -0.25)

    def test_a_rising_stock_gives_the_candles_that_confirm_a_long(self):
        from alpaca_paper_trader import parse_alpaca_timestamp
        import entry_confirmation_rules as rules

        self.now = ny("2026-12-16 11:07")
        bars = self.broker.handle("GET", "/v2/stocks/UP/bars", {"timeframe": "15Min", "start": "2026-12-11T14:30:00Z",
                                                                "end": "2026-12-16T15:51:00Z"}, None)["bars"]
        minutes = self.broker.handle("GET", "/v2/stocks/UP/bars", {"timeframe": "1Min", "start": "2026-12-16T14:30:00Z",
                                                                   "end": "2026-12-16T16:07:00Z"}, None)["bars"]
        bars = rules.completed(rules.regular_hours(bars, parse=parse_alpaca_timestamp, tz=NY), data_end=ny(
            "2026-12-16 10:51"), minutes=15, parse=parse_alpaca_timestamp)
        today = [b for b in bars if b["t"].startswith("2026-12-16")]
        result = rules.evaluate("long", bars, minutes, session_bars=today, parse=parse_alpaca_timestamp, tz=NY)
        self.assertTrue(result["confirmed"], result["reason"])

    def test_every_request_is_recorded_and_an_unknown_one_is_refused(self):
        self.buy()
        with self.assertRaises(BrokerError):
            self.broker.handle("PATCH", "/v2/account/configurations", {}, {})
        self.assertEqual([r["method"] for r in self.broker.requests], ["POST", "PATCH"])


class GuardTests(Case):
    def run_guarded(self, code: str, speed: float = 60.0, live_files: tuple[str, ...] = (), **env) -> str:
        """``code`` in a python whose sitecustomize is the guard, as in the rehearsal folder."""
        server = serve(self.broker)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as live:
            site = Path(folder) / "site"
            site.mkdir()
            (site / "sitecustomize.py").write_bytes((ROOT / "rehearsal" / "guard.py").read_bytes())
            for name in live_files:
                (Path(live) / name).write_text("x", encoding="utf-8")
            real = time.time()
            done = subprocess.run(
                [sys.executable, "-c", code], cwd=folder, capture_output=True, text=True, errors="replace", timeout=120,
                env={**os.environ, "PYTHONPATH": f"{site}{os.pathsep}{ROOT}", "REHEARSAL_PORT": str(server.server_port),
                     "REHEARSAL_CLOCK": f"{real},{ny('2026-12-24 09:00').timestamp()},{speed}", "REHEARSAL_ROOT": folder,
                     "REHEARSAL_LIVE": live, **env})
            log = Path(folder) / "guard.log"
            self.guard_log = log.read_text(encoding="utf-8") if log.is_file() else ""
            self.code = done.returncode
            return done.stdout + done.stderr

    def test_alpaca_calls_reach_only_the_fake_broker(self):
        out = self.run_guarded("from alpaca_paper_trader import alpaca_request as a\n"
                               "print(a('GET', '/v2/account')['id'])")
        self.assertIn("rehearsal-account", out)

    def test_no_other_address_can_be_reached(self):
        out = self.run_guarded(
            "import socket, urllib.request\n"
            "for f in (lambda: urllib.request.urlopen('https://api.alpaca.markets/v2/account', timeout=5),\n"
            "          lambda: socket.create_connection(('paper-api.alpaca.markets', 443), 5),\n"
            "          lambda: socket.create_connection(('1.1.1.1', 443), 5),\n"
            "          lambda: __import__('http.client').client.HTTPSConnection('data.alpaca.markets', timeout=5).connect(),\n"
            "          lambda: __import__('curl_cffi')):\n"
            "    try:\n"
            "        f(); print('REACHED')\n"
            "    except Exception as e: print('blocked', type(e).__name__)")
        self.assertEqual(out.count("blocked"), 5, out)
        self.assertNotIn("REACHED", out)
        self.assertIn("api.alpaca.markets", self.guard_log)

    def test_the_live_folder_cannot_be_written(self):
        out = self.run_guarded(
            "import os, sqlite3, pathlib\n"
            "live = pathlib.Path(os.environ['REHEARSAL_LIVE'])\n"
            "for f in (lambda: (live / 'a.txt').write_text('x'), lambda: sqlite3.connect(live / 'a.db'),\n"
            "          lambda: os.replace('own.txt', live / 'b.txt'), lambda: os.mkdir(live / 'd')):\n"
            "    open('own.txt', 'w').close()\n"
            "    try:\n"
            "        f(); print('WROTE')\n"
            "    except Exception as e: print('blocked', type(e).__name__)\n"
            "print(sorted(p.name for p in live.iterdir()))")
        self.assertEqual(out.count("blocked"), 4, out)
        self.assertIn("[]", out)

    def test_the_side_doors_into_the_live_folder_are_closed(self):
        # code review 2026-12-16 (G1-G3)
        out = self.run_guarded(
            "import os, pathlib, shutil, socket, sqlite3, subprocess, sys\n"
            "live = pathlib.Path(os.environ['REHEARSAL_LIVE']); open('own.txt', 'w').close()\n"
            "udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\n"
            "for f in (lambda: shutil.copy2('own.txt', live / 'a.txt'),\n"
            "          lambda: sqlite3.connect('file:' + (live / 'a.db').as_posix(), uri=True),\n"
            "          lambda: open('\\\\\\\\?\\\\' + str(live / 'b.txt'), 'w'),\n"
            "          lambda: open(live / '.env'),\n"
            "          lambda: subprocess.run([sys.executable, '-S', '-c', '1']),\n"
            "          lambda: subprocess.run([sys.executable, '-W', 'ignore', '-BS', '-c', '1']),\n"
            "          lambda: udp.sendto(b'x', ('1.1.1.1', 53)), lambda: socket.gethostbyname('example.com')):\n"
            "    try:\n"
            "        f(); print('PASSED')\n"
            "    except Exception as e: print('blocked', type(e).__name__)\n"
            "print(sorted(p.name for p in live.iterdir()))", live_files=(".env", "seen.txt"))
        self.assertEqual(out.count("blocked"), 8, out)
        self.assertIn("['.env', 'seen.txt']", out)

    def test_the_live_folder_can_be_read_and_copied_from(self):
        out = self.run_guarded("import os, pathlib, shutil\n"
                               "shutil.copy2(pathlib.Path(os.environ['REHEARSAL_LIVE']) / 'seen.txt', 'mine.txt')\n"
                               "print('COPIED', pathlib.Path('mine.txt').read_text())", live_files=("seen.txt",))
        self.assertIn("COPIED x", out)

    def test_only_rehearsed_programs_can_be_started(self):
        out = self.run_guarded("import subprocess\n"
                               "try:\n    subprocess.run(['whoami.exe']); print('STARTED')\n"
                               "except Exception as e: print('blocked', type(e).__name__)")
        self.assertIn("blocked", out)

    def test_the_clock_is_the_rehearsal_day_and_runs_fast(self):
        out = self.run_guarded(
            "import time, pandas as pd\nfrom datetime import date, datetime, timezone\nimport trading_clock as t\n"
            "a = datetime.now(t.EASTERN); r = time.perf_counter(); time.sleep(60); b = datetime.now(t.EASTERN)\n"
            "print(date.today(), a.strftime('%H'), 55 < (b - a).total_seconds() < 300, time.perf_counter() - r < 5)\n"
            "print(t.minutes_to_close(b) > 200, isinstance(pd.Timestamp(b).to_pydatetime(), datetime),\n"
            "      isinstance(date(2026, 1, 1), date), datetime.fromisoformat('2026-12-24T10:00:00+00:00') < b)")
        self.assertIn("2026-12-24 09 True True", out)
        self.assertIn("True True True True", out)

    def test_a_fresh_file_is_not_old(self):
        out = self.run_guarded("import pathlib, time\np = pathlib.Path('fresh.lock'); p.write_text('x')\n"
                               "print('age', abs(time.time() - p.stat().st_mtime) < 5)")
        self.assertIn("age True", out)

    def test_without_its_settings_a_guarded_python_does_not_run_at_all(self):
        out = self.run_guarded("print('RAN')", REHEARSAL_PORT="")
        self.assertNotIn("RAN", out)
        self.assertEqual(self.code, 97)


class DayTests(unittest.TestCase):
    def test_a_weekend_or_holiday_nightly_is_rehearsed_as_the_next_session(self):
        self.assertEqual(next_session(date(2027, 1, 2)), date(2027, 1, 4))  # Saturday: Monday
        self.assertEqual(next_session(date(2026, 12, 25)), date(2026, 12, 28))  # Christmas, a Friday
        self.assertEqual(next_session(date(2026, 12, 31)), date(2026, 12, 31))


if __name__ == "__main__":
    unittest.main()
