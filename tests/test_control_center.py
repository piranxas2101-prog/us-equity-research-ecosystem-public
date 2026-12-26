"""Control center: security boundary and actions (no real registry or launcher)."""
from __future__ import annotations

from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
import unittest
from unittest import mock

import control_center as cc


class ControlCenterHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "output").mkdir()
        (self.root / "start_full_research_with_notify.ps1").write_text("# test", encoding="utf-8")
        self.launched: list[Path] = []
        actions = cc.Actions(self.root, launcher=lambda path: self.launched.append(path) or 4242)
        self.token = "test-token-123"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), cc.make_handler(cc.Views(self.root), actions, self.token, 0))
        self.port = self.server.server_address[1]
        # the handler was built for port 0; rebuild with the real port so Host/Origin checks match
        self.server.RequestHandlerClass = cc.make_handler(cc.Views(self.root), actions, self.token, self.port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, method: str, path: str, *, host: str | None = None, headers: dict | None = None, body: bytes | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host or f"127.0.0.1:{self.port}")
        for key, value in (headers or {}).items():
            conn.putheader(key, value)
        conn.putheader("Content-Length", str(len(body or b"")))
        conn.endheaders(body)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response, data

    def action(self, path: str, payload: dict, **overrides):
        headers = {"Origin": f"http://127.0.0.1:{self.port}", "X-Control-Token": self.token, "Content-Type": "application/json"}
        headers.update(overrides)
        return self.request("POST", path, headers={k: v for k, v in headers.items() if v is not None},
                            body=json.dumps(payload).encode())

    def test_page_carries_session_token_and_strict_headers(self):
        response, body = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        self.assertIn(self.token.encode(), body)
        self.assertIn("frame-ancestors 'none'", response.getheader("Content-Security-Policy"))
        self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")

    def test_foreign_host_header_is_refused(self):  # DNS rebinding
        response, _ = self.request("GET", "/api/status", host="evil.example:80")
        self.assertEqual(response.status, 403)

    def test_actions_need_token_origin_and_json(self):
        path = "/api/actions/start-research-run"
        self.assertEqual(self.action(path, {}, **{"X-Control-Token": None})[0].status, 403)
        self.assertEqual(self.action(path, {}, **{"X-Control-Token": "wrong"})[0].status, 403)
        self.assertEqual(self.action(path, {}, Origin="https://evil.example")[0].status, 403)
        self.assertEqual(self.action(path, {}, Origin=None)[0].status, 403)
        self.assertEqual(self.action(path, {}, **{"Content-Type": "text/plain"})[0].status, 415)
        self.assertEqual(self.launched, [])

    def test_only_whitelisted_actions_exist(self):
        self.assertEqual(self.action("/api/actions/run-shell", {"cmd": "whoami"})[0].status, 404)
        self.assertEqual(self.action("/api/actions/start-trader", {})[0].status, 404)
        self.assertEqual(self.request("OPTIONS", "/api/actions/start-research-run")[0].status, 405)
        self.assertEqual(self.request("GET", "/../.env")[0].status, 404)

    def test_research_run_starts_once_and_is_logged(self):
        response, body = self.action("/api/actions/start-research-run", {})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(json.loads(body)["research_only"], True)
        self.assertEqual(len(self.launched), 1)
        log = (self.root / "data" / "control_center" / "actions.jsonl").read_text(encoding="utf-8")
        self.assertIn("start_research_run", log)

    def test_launcher_uses_flags_under_which_windowless_powershell_really_runs(self):
        from unittest import mock

        with mock.patch.object(cc.subprocess, "Popen") as popen:
            popen.return_value.pid = 99
            self.assertEqual(cc.Actions(self.root)._launch_detached(self.root / "x.ps1"), 99)
        flags = popen.call_args.kwargs["creationflags"]
        self.assertEqual(flags & 0x00000008, 0)  # DETACHED_PROCESS makes powershell.exe exit without running the script
        self.assertTrue(flags & 0x08000000)       # CREATE_NO_WINDOW: hidden console instead

    def test_second_run_is_refused_while_one_is_active(self):
        pointer = {"run_id": "full_research_x", "status": "running_pipeline", "pid": os.getpid()}
        (self.root / "output" / "full_research_control_plane_background_latest.json").write_text(json.dumps(pointer), encoding="utf-8")
        response, body = self.action("/api/actions/start-research-run", {})
        self.assertEqual(response.status, 400)
        self.assertIn("already active", json.loads(body)["error"])
        self.assertEqual(self.launched, [])

    def test_a_reused_pid_is_not_an_active_run(self):
        """Code review 2026-12-14 (H2): the dead run's PID now belongs to another program (here: this test)."""
        pointer = {"run_id": "full_research_x", "status": "running_pipeline", "pid": os.getpid(),
                   "started_at": "2026-11-12T00:36:55+02:00"}
        (self.root / "output" / "full_research_control_plane_background_latest.json").write_text(
            json.dumps(pointer), encoding="utf-8")
        with mock.patch("fallback_research.process_created", return_value=datetime.now(timezone.utc)):
            views = cc.Views(self.root)
            status = views.status()["run"]
            self.assertEqual((status["process_alive"], status["stalled"]), (False, True))
            self.assertFalse(views.health()["run"]["process_alive"])
            response, body = self.action("/api/actions/start-research-run", {})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(len(self.launched), 1)

    def test_progress_counts_scanned_and_deferred_symbols_apart(self):
        routes = [{"ticker": "ABC"}, {"ticker": "XYZ"},
                  {"ticker": "FUND", "defer_market_scan": True, "separate_lane": "etf_lane"},
                  {"ticker": "ABCW", "defer_market_scan": True, "issuer_ticker": "ABC"}]
        (self.root / "output" / "all_listed_universe_routes_latest.json").write_text(
            json.dumps({"routes": routes}), encoding="utf-8")
        (self.root / "logs").mkdir()
        (self.root / "logs" / "full_research_control_plane_1.out.log").write_text(
            "[OK] ABC | x\n[DEFER] ABCW | linked\n[DEFER] FUND | lane\n", encoding="utf-8")
        views = cc.Views(self.root)
        progress = views._progress({"status": "running_pipeline", "started_at": "2026-09-29T00:00:00+00:00"})
        self.assertEqual((progress["babis_scanned"], progress["babis_deferred"], progress["babis_to_scan"]), (1, 2, 2))
        self.assertEqual(progress["lanes"], {"etf_lane": 1, "issuer_card": 1})
        self.assertEqual(views.lanes()["by_ticker"]["FUND"], {"lane": "etf_lane", "issuer_ticker": None})

    def test_step_timings_are_shown_only_for_the_current_run(self):
        timings = {"run_id": "full_research_x", "current_step": "giannis_triage", "updated_at": "t",
                   "steps": [{"key": "babis_refresh", "agent": "babis", "started_at": "a", "finished_at": "b", "seconds": 5},
                             {"key": "giannis_triage", "agent": "giannis", "started_at": "b", "finished_at": None}]}
        (self.root / "output" / "pipeline_step_timings_latest.json").write_text(json.dumps(timings), encoding="utf-8")
        views = cc.Views(self.root)
        steps = views._steps({"run_id": "full_research_x"})
        self.assertEqual((steps["current_step"], [s["agent"] for s in steps["steps"]]), ("giannis_triage", ["babis", "giannis"]))
        self.assertIsNone(views._steps({"run_id": "another_run"}))

    def test_an_interrupted_run_is_a_finished_state_not_a_stalled_one_and_a_new_run_may_start(self):
        pointer = {"run_id": "full_research_x", "status": "interrupted", "pid": 999999, "last_step": "control_plane_batch"}
        (self.root / "output" / "full_research_control_plane_background_latest.json").write_text(json.dumps(pointer), encoding="utf-8")
        status = cc.Views(self.root).status()["run"]
        self.assertEqual((status["status"], status["stalled"], status["process_alive"]), ("interrupted", False, False))
        response, body = self.action("/api/actions/start-research-run", {})
        self.assertEqual(response.status, 200, body)

    def test_trading_view_reads_the_session_reports_and_never_writes(self):
        response, body = self.request("GET", "/api/trading")
        self.assertEqual((response.status, json.loads(body)["report"]), (200, None))
        folder = self.root / "output" / "paper_session"
        folder.mkdir()
        for name, average in (("20261109", -0.05), ("20261110", -1.76)):
            (folder / f"session_report_{name}.json").write_text(json.dumps({
                "session_date": f"{name[:4]}-{name[4:6]}-{name[6:]}", "spy_open_to_close_pct": 0.28,
                "day_result": {"positions": 25, "average_result_pct": average, "winners": 9, "losers": 15},
                "entries": {"total": 37}, "koulis": {"approved_count": 168, "approved": [{"ticker": "X"}] * 5},
                "held_positions": [{"ticker": "AEM", "result_pct": 1.0}, {"ticker": "NVDA", "result_pct": None}],
                "flip_shadow": {"flips": 17, "cases": [{"ticker": "X"}]},
                "news": {"statuses": {"found": 1}, "material": [{"symbol": "NVDA"}] * 80, "unknown_symbols": ["Q"]},
            }), encoding="utf-8")
        (folder / "session_report_latest.json").write_text("{}", encoding="utf-8")
        before = sorted(p.name for p in folder.iterdir())
        data = json.loads(self.request("GET", "/api/trading")[1])
        self.assertEqual((data["session"], data["sessions"]), ("20261110", ["20261110", "20261109"]))
        self.assertEqual(data["history"][0]["held_average_pct"], 1.0)        # the unknown result is not a zero
        self.assertNotIn("approved", data["report"]["koulis"])
        self.assertNotIn("cases", data["report"]["flip_shadow"])
        self.assertEqual((len(data["report"]["news"]["material"]), data["report"]["news"]["material_total"]), (60, 80))
        self.assertIsNone(data["learning"])
        older = json.loads(self.request("GET", "/api/trading?session=20261109")[1])
        self.assertEqual(older["report"]["day_result"]["average_result_pct"], -0.05)
        fallback = json.loads(self.request("GET", "/api/trading?session=..%2F..%2Fsecret")[1])
        self.assertEqual(fallback["session"], "20261110")                    # an unknown name falls back, no path use
        self.assertEqual(sorted(p.name for p in folder.iterdir()), before)

    def test_live_view_builds_today_from_the_session_files_and_says_how_fresh_they_are(self):
        quiet = json.loads(self.request("GET", "/api/trading/live")[1])
        self.assertEqual((quiet["active"], quiet["report"]), (False, None))
        self.assertTrue(all(s["updated_at"] is None for s in quiet["sources"]))     # no file: unknown, not a time
        stamp = datetime.now().astimezone().isoformat()
        out = self.root / "output"
        (out / "multi_day_monitor_latest.json").write_text(json.dumps({
            "run_timestamp": stamp, "positions": 2, "holds_count": 2, "actions_count": 0,
            "holds": [{"ticker": "AEM", "agent": "yankos", "trade_direction": "long", "position_plpc": 0.0123},
                      {"ticker": "NVDA", "agent": "yankos", "trade_direction": "short", "position_plpc": None}]}),
            encoding="utf-8")
        (out / "miltos_entry_stalker_latest.json").write_text(json.dumps({
            "run_timestamp": stamp, "entry_window_open": True, "still_waiting_count": 1,
            "still_waiting": [{"agent_name": "yankos", "ticker": "MU", "trade_direction": "long",
                               "entry_trigger_reason": "no break"}]}), encoding="utf-8")
        before = sorted(p.name for p in out.rglob("*"))
        live = json.loads(self.request("GET", "/api/trading/live")[1])
        self.assertTrue(live["active"])
        held = {h["ticker"]: h["result_pct"] for h in live["report"]["held_positions"]}
        self.assertEqual(held, {"AEM": 1.23, "NVDA": None})
        self.assertIsNone(live["report"]["spy_open_to_close_pct"])                   # known only after the close
        self.assertEqual(live["miltos"]["still_waiting"][0]["ticker"], "MU")
        self.assertEqual(live["monitors"]["multi_day_monitor"]["positions"], 2)
        fresh = {s["key"]: s["today"] for s in live["sources"]}
        self.assertEqual((fresh["multi_day"], fresh["miltos"], fresh["koulis"]), (True, True, False))
        self.assertEqual(sorted(p.name for p in out.rglob("*")), before)             # nothing written

    def test_the_logo_is_the_owners_picture_when_saved_else_the_drawing(self):
        assets = Path(self.tmp.name) / "assets"
        assets.mkdir()
        (assets / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
        views = cc.Views(self.root)
        self.assertEqual(views.logo(assets)[1], "image/svg+xml")
        (assets / "logo_local.png").write_bytes(b"\x89PNG")
        self.assertEqual(views.logo(assets), (b"\x89PNG", "image/png"))
        # the page serves the drawing that ships with it: checked on a copy of it, so the owner's own picture saved
        # next to the real page (logo_local.png, git-ignored) never changes the result (2026-11-20)
        shipped = Path(self.tmp.name) / "shipped"
        shipped.mkdir()
        (shipped / "logo.svg").write_bytes((cc.ASSETS / "logo.svg").read_bytes())
        self.server.RequestHandlerClass = cc.make_handler(cc.Views(self.root), cc.Actions(self.root), self.token,
                                                          self.port, assets=shipped)
        response, body = self.request("GET", "/logo")
        self.assertEqual((response.status, response.getheader("Content-Type")), (200, "image/svg+xml"))
        self.assertIn(b"<svg", body)

    def test_learning_counts_come_from_the_indexes_and_are_kept_until_the_file_changes(self):
        import sqlite3

        (self.root / "data").mkdir()
        path = self.root / "data" / "market_intel.db"
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE agent_learning_episodes (episode_id TEXT PRIMARY KEY, agent_id TEXT, observed_at TEXT)")
        conn.execute("CREATE TABLE agent_learning_outcomes (outcome_id TEXT PRIMARY KEY, episode_id TEXT)")
        conn.execute("CREATE TABLE agent_model_registry (agent_id TEXT, task_id TEXT, model_version TEXT, state TEXT,"
                     " training_rows INTEGER, updated_at TEXT)")
        conn.executemany("INSERT INTO agent_learning_episodes VALUES (?,?,?)",
                         [("e1", "yankos", "2026-11-09"), ("e2", "yankos", "2026-11-10"), ("e3", "babis", "2026-11-08")])
        conn.executemany("INSERT INTO agent_learning_outcomes VALUES (?,?)", [("o1", "e1"), ("o2", "e1"), ("o3", "e2")])
        conn.commit()
        conn.close()
        views = cc.Views(self.root)
        learning = views.agents()["learning"]
        self.assertEqual(learning, [
            {"agent_id": "yankos", "episodes": 2, "outcomes": 3, "last_recorded": "2026-11-10"},
            {"agent_id": "babis", "episodes": 1, "outcomes": 0, "last_recorded": "2026-11-08"}])
        self.assertIs(views.agents()["learning"], learning)          # the file did not change: the kept answer
        self.assertIsNotNone(views.agents()["learning_counted_at"])
        # the nightly keeps writing the file: the kept answer stands for ten minutes, then it is counted again
        conn = sqlite3.connect(path)
        conn.execute("INSERT INTO agent_learning_outcomes VALUES ('o4','e3')")
        conn.commit()
        conn.close()
        os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 10**9))
        start = views._clock()
        views._clock = lambda: start + 60
        self.assertIs(views.agents()["learning"], learning)
        views._clock = lambda: start + cc.LEARNING_REFRESH_SECONDS + 1
        recounted = {row["agent_id"]: row["outcomes"] for row in views.agents()["learning"]}
        self.assertEqual(recounted, {"yankos": 3, "babis": 1})

    def test_an_unused_run_leaves_memory_and_a_used_one_stays(self):
        views = cc.Views(self.root)
        folder = self.root / "output" / "runs" / "full_research_20261215_004533"
        folder.mkdir(parents=True)
        manifest = folder / "manifest.json"
        manifest.write_text("{}", encoding="utf-8")
        kept = {"run_id": folder.name, "records": {}}
        start = 1_000_000.0
        views._clock = lambda: start
        views._run_cache = {f"{folder.name}:{manifest.stat().st_mtime_ns}": kept}
        self.assertIs(views.run_records(folder.name), kept)
        views._clock = lambda: start + cc.RUN_IDLE_SECONDS - 1
        self.assertFalse(views.release_idle_run())
        self.assertIs(views.run_records(folder.name), kept)          # read again: the idle time starts over
        views._clock = lambda: start + cc.RUN_IDLE_SECONDS + 1
        self.assertFalse(views.release_idle_run())
        views._clock = lambda: start + 2 * cc.RUN_IDLE_SECONDS
        with views._lock:                                            # a run is being loaded: never wait for it
            self.assertFalse(views.release_idle_run())
        self.assertTrue(views.release_idle_run())
        self.assertEqual(views._run_cache, {})
        self.assertFalse(views.release_idle_run())

    def test_the_running_server_releases_the_idle_run_by_itself(self):
        views = cc.Views(self.root)
        views._run_cache = {"old": {"records": {}}}
        server = cc.ControlCenterServer(("127.0.0.1", 0), cc.make_handler(views, cc.Actions(self.root), self.token, 0), views)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while views._run_cache and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(views._run_cache, {})
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)

    def test_only_reads_exist_for_trading(self):
        for path in ("/api/trading", "/api/trading/live", "/logo"):
            response, _ = self.action(path, {})
            self.assertEqual(response.status, 404)

    def test_status_view_works_without_any_run(self):
        response, body = self.request("GET", "/api/status")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(body)["runs"], [])

    # -- the home page "Σήμερα" and the strip at the top (owner 2026-11-18)
    def test_today_and_health_work_on_an_empty_ecosystem_and_are_reads_only(self):
        for path in ("/api/today", "/api/health"):
            response, body = self.request("GET", path)
            self.assertEqual(response.status, 200, body)
            self.assertEqual(self.action(path, {})[0].status, 404)
        today = json.loads(self.request("GET", "/api/today")[1])
        self.assertEqual((today["held"]["positions"], today["held"]["mean_pct"], today["market"]), (0, None, None))
        self.assertEqual(today["review"], {"open": 0, "lanes": {"strong": 0, "weak": 0, "none": 0}, "reasons": {}})

    def test_today_lists_positions_near_their_stop_and_keeps_unknowns_unknown(self):
        from datetime import date

        folder = self.root / "output" / "paper_session"
        folder.mkdir()
        held = [{"ticker": "FAR", "agent": "yankos", "direction": "long", "result_pct": -1.0, "stop_pct": 10.0, "expires": "2027-01-01"},
                {"ticker": "NEAR", "agent": "yankos", "direction": "long", "result_pct": -6.0, "stop_pct": 7.0, "expires": "2026-11-18"},
                {"ticker": "UP", "agent": "periklis", "direction": "short", "result_pct": 4.0, "stop_pct": 8.0, "expires": "2026-11-19"},
                {"ticker": "NORES", "agent": "yankos", "direction": "long", "result_pct": None, "stop_pct": 5.0, "expires": "bad"},
                {"ticker": "NOSTOP", "agent": "yankos", "direction": "long", "result_pct": -3.0, "stop_pct": None}]
        for name, spy in (("20261116", -1.29), ("20261117", None)):
            (folder / f"session_report_{name}.json").write_text(json.dumps({
                "session_date": f"2026-11-{name[-2:]}", "spy_open_to_close_pct": spy,
                "day_result": {"positions": 3, "average_result_pct": 0.07}, "held_positions": held,
                "koulis": {"approved_count": 5, "blocked_count": 7, "blocked_reasons": {"a": 2, "b": 5}}}), encoding="utf-8")
        before = sorted(p.name for p in (self.root / "output").rglob("*"))
        today = cc.Views(self.root).today(date(2026, 11, 18))
        self.assertEqual([p["ticker"] for p in today["held"]["near_stop"]], ["NEAR", "FAR"])   # least room first
        self.assertEqual((today["held"]["near_stop"][0]["room_pct"], today["held"]["near_stop"][0]["used_pct"]), (1.0, 86))
        self.assertEqual([p["ticker"] for p in today["held"]["expiring"]], ["NEAR", "UP"])       # a bad date is skipped
        yankos = next(g for g in today["held"]["groups"] if g["agent"] == "yankos")
        self.assertEqual((yankos["positions"], yankos["known"], yankos["mean_pct"]), (4, 3, -3.33))  # unknown is not a zero
        self.assertEqual((today["held"]["positions"], today["held"]["with_result"]), (5, 4))
        self.assertEqual([h["excess_pct"] for h in today["history"]], [None, 1.36])            # SPY unknown: excess unknown
        self.assertEqual(list(today["session"]["koulis"]["top_reason"]), ["b", 5])
        self.assertEqual(sorted(p.name for p in (self.root / "output").rglob("*")), before)    # nothing written

    def test_health_asks_ollama_and_never_starts_it(self):
        asked = []
        views = cc.Views(self.root, ollama_probe=lambda: asked.append(1) or False)
        health = views.health()
        self.assertEqual((health["ollama"], asked, health["run"]["run_id"], health["progress"]), (False, [1], None, None))
        self.assertEqual(health["session"], {"files_today": 0, "last_write": None, "fresh": False})


class FakeChat:
    def __init__(self, available: bool = False) -> None:
        self._available = available

    def available(self) -> bool:
        return self._available

    def generate(self, system: str, prompt: str) -> str:
        return "μέσο 18"


class JarvisPageTests(unittest.TestCase):
    """The Jarvis page: report, proposals with yes / no / later, chat - through the same token/Origin/JSON path."""

    request = ControlCenterHttpTests.request
    action = ControlCenterHttpTests.action

    def setUp(self) -> None:
        import jarvis_state

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "output").mkdir()
        self.token = "test-token-123"
        actions = cc.Actions(self.root, launcher=lambda path: 4242, chat_client=FakeChat(),
                             ollama_starter=lambda: False)
        self.actions = actions
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), cc.make_handler(cc.Views(self.root), actions, self.token, 0))
        self.port = self.server.server_address[1]
        self.server.RequestHandlerClass = cc.make_handler(cc.Views(self.root), actions, self.token, self.port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.state = jarvis_state

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, path: str) -> dict:
        response, body = self.request("GET", path)
        self.assertEqual(response.status, 200, body)
        return json.loads(body)

    def proposal(self) -> str:
        conn = self.state.connect(self.root / "data" / "jarvis" / "proposals.sqlite3")
        check_id = "flip_shadow_s8"
        try:
            pid, _ = self.state.upsert_proposal(conn, self.state.Proposal(
                source="check", source_key=check_id, title="Flip", evidence={"verdict": "passes"}),
                session_date="2026-11-16")
        finally:
            conn.close()
        return pid

    def test_jarvis_view_says_what_waits_for_the_owner(self):
        self.assertIn("owner", self.get("/api/jarvis"))
        self.assertTrue(self.get("/api/jarvis")["owner"])

    def test_jarvis_view_without_files(self):
        data = self.get("/api/jarvis")
        self.assertEqual((data["proposals"], data["report_md"], data["dates"], data["chat"]), ([], None, [], []))

    def test_jarvis_view_shows_the_last_results_reading(self):  # owner 2026-12-23
        self.assertIsNone(self.get("/api/jarvis")["results_md"])
        path = self.root / "output" / "results_today_latest.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Αποτελέσματα εταιρειών", encoding="utf-8")
        self.assertEqual(self.get("/api/jarvis")["results_md"], "# Αποτελέσματα εταιρειών")

    def test_jarvis_view_reads_report_by_day(self):
        folder = self.root / "output" / "jarvis"
        folder.mkdir()
        (folder / "report_2026-11-13.md").write_text("# παλιά", encoding="utf-8")
        (folder / "report_2026-11-16.md").write_text("# νέα", encoding="utf-8")
        (folder / "report_latest.md").write_text("# νέα", encoding="utf-8")
        self.assertEqual(self.get("/api/jarvis")["dates"], ["2026-11-16", "2026-11-13"])
        self.assertEqual(self.get("/api/jarvis?day=2026-11-13")["report_md"], "# παλιά")
        self.assertEqual(self.get("/api/jarvis?day=../../.env")["report_md"], "# νέα")  # bad day: the latest

    def test_decision_needs_token(self):
        pid = self.proposal()
        response, _ = self.action("/api/actions/jarvis-decision", {"proposal_id": pid, "decision": "yes"},
                                  **{"X-Control-Token": "wrong"})
        self.assertEqual(response.status, 403)
        self.assertEqual([p["state"] for p in self.get("/api/jarvis")["proposals"]], ["open"])

    def test_decision_is_recorded_and_logged(self):
        pid = self.proposal()
        response, body = self.action("/api/actions/jarvis-decision", {"proposal_id": pid, "decision": "yes", "note": "ok"})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(json.loads(body)["state"], "approved")
        self.assertEqual(self.get("/api/jarvis")["proposals"], [])
        log = (self.root / "data" / "control_center" / "actions.jsonl").read_text(encoding="utf-8")
        self.assertIn('"action": "jarvis_decision"', log)

    def test_bad_decision_is_400(self):
        pid = self.proposal()
        self.assertEqual(self.action("/api/actions/jarvis-decision", {"proposal_id": pid, "decision": "maybe"})[0].status, 400)

    def test_decision_never_touches_learning_registry(self):
        intel = self.root / "data" / "market_intel.db"
        intel.parent.mkdir(parents=True, exist_ok=True)
        intel.write_bytes(b"untouched")
        pid = self.proposal()
        self.action("/api/actions/jarvis-decision", {"proposal_id": pid, "decision": "yes"})
        self.assertEqual(intel.read_bytes(), b"untouched")

    def test_chat_rejects_empty_or_long_question(self):
        self.assertEqual(self.action("/api/actions/jarvis-chat", {"question": "x" * 501})[0].status, 400)
        self.assertEqual(self.action("/api/actions/jarvis-chat", {"question": "  "})[0].status, 400)

    def test_chat_with_ollama_down_is_200_and_kept(self):
        response, body = self.action("/api/actions/jarvis-chat", {"question": "τι έγινε;"})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(json.loads(body)["ollama"], "down")
        self.assertEqual([t["question"] for t in self.get("/api/jarvis")["chat"]], ["τι έγινε;"])
        log = (self.root / "data" / "control_center" / "actions.jsonl").read_text(encoding="utf-8")
        self.assertIn("jarvis_chat", log)
        self.assertNotIn("Ollama δεν τρέχει", log)  # the question is logged, not the answer


class JarvisStartsOllamaTests(JarvisPageTests):
    def test_default_starter_is_jarvis_chat_server_start(self):
        self.assertIs(cc.Actions(self.root)._ollama_starter, None)  # None: the module's starter, looked up per call
        self.assertTrue(callable(cc.JARVIS_OLLAMA_STARTER))

    def test_chat_action_lets_jarvis_start_ollama(self):
        calls = []
        self.actions._ollama_starter = lambda: calls.append(1) or False  # FakeChat is down: Jarvis tries to start it
        response, body = self.action("/api/actions/jarvis-chat", {"question": "τι έγινε;"})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(calls, [1])
        log = (self.root / "data" / "control_center" / "actions.jsonl").read_text(encoding="utf-8")
        self.assertIn("ollama_started", log)


if __name__ == "__main__":
    unittest.main()


class ReviewSuggestionTests(unittest.TestCase):
    """Owner 2026-11-17: each classification review carries Jarvis's suggestion; applying it stays the owner's click."""

    def test_review_items_carry_a_suggestion(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            conn = sqlite3.connect(root / "data" / "research_registry.db")
            conn.execute("CREATE TABLE classification_review_item (venue_code TEXT, ticker TEXT, name TEXT, status TEXT,"
                         " reason TEXT, current_node TEXT, votes_json TEXT, advisory_json TEXT, first_seen_at TEXT)")
            votes = json.dumps([{"source": "profile", "basis": "explicit_provider_alias", "node": "tech.a"},
                                {"source": "directory", "basis": "explicit_internal_industry_crosswalk", "node": "tech.b"}])
            conn.execute("INSERT INTO classification_review_item VALUES ('Q','X','x','open','no_two_sources_agree',NULL,?,'[]','t')",
                         (votes,))
            conn.commit()
            conn.close()
            views = cc.Views(root)
            views.taxonomy = lambda: ({}, {})
            item = views.review()["items"][0]
        self.assertEqual((item["suggestion"]["decision"], item["suggestion"]["node"]), ("choose", "tech.a"))
