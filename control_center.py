"""Κέντρο Ελέγχου: a local control center for the research ecosystem.

Shows what the agents did (runs, symbols, sectors, agents, classification review) and,
read-only from the files the afternoon session writes, the paper trading: the session,
the positions held and closed, the headlines and the shadow measurements (owner 2026-11-11).
Since 2026-11-18 (owner's new design) the home page "Σήμερα" answers three questions - what waits for the owner,
how the paper sessions went, what runs now - and a strip on every page shows the nightly, the session and Ollama.
The review desk groups the open symbols by Jarvis's suggestion; accepting a group still sends one governed,
reversible decision per symbol.
It allows exactly two actions: an owner decision on a classification review item
(through Babis's governed, reversible batch) and starting a research-only full run.
There is no endpoint that reaches Alpaca, a trader launcher or any shell command.

Security model (the machine must not become reachable through this page):
- listens on 127.0.0.1 only; requests whose Host header is not this server are refused
  (DNS-rebinding protection);
- every action needs the per-start session token, a same-origin Origin header and a JSON
  body, so another website open in the browser cannot trigger one (CSRF protection);
- databases are opened read-only for every view; actions are appended to an audit log.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import threading
import time
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse
import webbrowser

from fallback_research import recorded_process_alive

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "dashboard_assets" / "control_center"
HOST = "127.0.0.1"
DEFAULT_PORT = 8770
STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}
# the logo: the owner's own picture when he has saved one next to the page (git-ignored, never published), else the
# drawing that ships with the page
LOGO_LOCAL = (("logo_local.png", "image/png"), ("logo_local.jpg", "image/jpeg"), ("logo_local.webp", "image/webp"))
LOGO_DEFAULT = ("logo.svg", "image/svg+xml")
LOGO_MAX_BYTES = 2 * 1024 * 1024
# the files the afternoon session rewrites while it runs (read only; the live page shows how fresh each one is)
LIVE_SOURCES = (("preopen", "Έλεγχος πριν το άνοιγμα", "preopen/preopen_check_latest.json"),
                ("koulis", "Koulis", "koulis_order_intents_latest.json"),
                ("miltos", "Miltos", "miltos_entry_stalker_latest.json"),
                ("yankos_trades", "Εντολές Yankos", "yankos_paper_trades_latest.json"),
                ("periklis_trades", "Εντολές Periklis", "periklis_paper_trades_latest.json"),
                ("yankos_monitor", "Παρακολούθηση Yankos", "yankos_position_monitor_latest.json"),
                ("periklis_monitor", "Παρακολούθηση Periklis", "periklis_position_monitor_latest.json"),
                ("multi_day", "Παρακολούθηση πολλών ημερών", "multi_day_monitor_latest.json"))
TERMINAL_RUN_STATES = {"completed", "completed_review_required", "failed", "stopped_by_owner", "interrupted"}
MAX_BODY = 16 * 1024
TRADING_HISTORY_SESSIONS = 60
TRADING_NEWS_ROWS = 60
LAUNCH_FLAGS = 0x00000200 | 0x08000000  # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
JARVIS_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
JARVIS_QUESTION_MAX = 500
JARVIS_CHAT_TURNS = 50
# the home page "Σήμερα" (owner 2026-11-18)
TODAY_NEAR_STOP_ROWS = 5
TODAY_EXPIRY_DAYS = 2  # positions whose horizon ends today or in the next two days
TODAY_HISTORY_SESSIONS = 12
LIVE_FRESH_SECONDS = 600  # same as the live page: a session file rewritten within 10 minutes
LEARNING_REFRESH_SECONDS = 600  # the agents page re-counts learning at most every 10 minutes while the file changes
RUN_IDLE_SECONDS = 600  # a run's records (~400 MB) leave memory after 10 minutes without a read (owner 2026-12-15)
OLLAMA_PROBE_URL = "http://127.0.0.1:11434/api/version"


def ollama_running(url: str = OLLAMA_PROBE_URL, timeout: float = 0.8) -> bool:
    """Whether the local Ollama server answers. Only asks; never starts it."""
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status == 200
    except (OSError, ValueError):
        return False


def _start_ollama() -> bool:
    import jarvis_chat

    return jarvis_chat.start_ollama_server(log_dir=ROOT / "logs")


# owner 2026-11-16: the Jarvis page starts the Ollama server when the owner asks a question and it is not running
JARVIS_OLLAMA_STARTER = _start_ollama


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_only(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=ON")
    return conn


def _json_file(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- views


class Views:
    """Read-only data for the page. Heavy run data is cached per manifest."""

    def __init__(self, root: Path = ROOT, ollama_probe: Any = None):
        self.root = root
        self._ollama_probe = ollama_probe or ollama_running
        self._clock = time.time
        self._lock = threading.Lock()
        self._run_cache: dict[str, Any] = {}
        self._run_used = 0.0  # when the kept run was last read
        self._live_cache: tuple[Any, dict[str, Any]] | None = None
        self._learning_cache: tuple[Any, list[dict[str, Any]], float] | None = None  # (file key, answer, counted at)
        self._taxonomy: tuple[dict, dict] | None = None
        self._lanes_cache: tuple[int, dict[str, Any]] | None = None

    # -- helpers
    def taxonomy(self) -> tuple[dict, dict]:
        if self._taxonomy is None:
            from research_registry.core import taxonomy
            self._taxonomy = taxonomy()
        return self._taxonomy

    def label(self, node: str | None) -> str | None:
        if not node:
            return None
        info = self.taxonomy()[1].get(node)
        return info[5] if info else node

    def runs(self) -> list[dict[str, Any]]:
        rows = []
        for manifest in (self.root / "output" / "runs").glob("*/manifest.json"):
            payload = _json_file(manifest) or {}
            rows.append({"run_id": manifest.parent.name, "captured_at": payload.get("captured_at"),
                         "artifacts": len(payload.get("artifacts") or []),
                         "full_market": manifest.parent.name.startswith("full_research_")})
        return sorted(rows, key=lambda row: str(row["captured_at"] or ""), reverse=True)

    def _default_run(self) -> str | None:
        runs = self.runs()
        full = [row for row in runs if row["full_market"]]
        return (full or runs or [{}])[0].get("run_id")

    def run_records(self, run_id: str | None) -> dict[str, Any]:
        """Verified per-symbol records of one archived run (hash-checked by the loader)."""
        from symbol_research_dashboard import LocalPacketReader, build_symbol_records, load_run

        run_id = run_id or self._default_run()
        if not run_id or "/" in run_id or "\\" in run_id or ".." in run_id:
            raise ValueError("Unknown run")
        manifest = self.root / "output" / "runs" / run_id / "manifest.json"
        if not manifest.is_file():
            raise ValueError("Unknown run")
        key = f"{run_id}:{manifest.stat().st_mtime_ns}"
        with self._lock:
            if key in self._run_cache:
                self._run_used = self._clock()
                return self._run_cache[key]
            _, artifacts, verified = load_run(manifest)
            reader = LocalPacketReader(self.root / "data" / "market_intel.db", run_id)
            try:
                records = build_symbol_records(artifacts, reader)
            finally:
                reader.close()
            data = {"run_id": run_id, "verified_artifacts": verified, "records": {row["ticker"]: row for row in records},
                    "audit_status": (artifacts.get("audit") or {}).get("status"),
                    "coverage": {"universe_total": artifacts["babis"].get("universe_total"),
                                 "routing": artifacts["babis"].get("universe_routing")}}
            self._run_cache = {key: data}  # keep one run in memory
            self._run_used = self._clock()
            return data

    def release_idle_run(self) -> bool:
        """Drop the kept run once nobody read it for RUN_IDLE_SECONDS; the next page reads it again from the archive.
        Never waits: while a run is being loaded the lock is held for seconds, and the server calls this between
        requests."""
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if not self._run_cache or self._clock() - self._run_used < RUN_IDLE_SECONDS:
                return False
            self._run_cache = {}
            return True
        finally:
            self._lock.release()

    def registry_nodes(self) -> dict[str, dict[str, Any]]:
        path = self.root / "data" / "research_registry.db"
        if not path.exists():
            return {}
        conn = read_only(path)
        try:
            snapshot = conn.execute("SELECT snapshot_id FROM universe_snapshot ORDER BY retrieved_at DESC, rowid DESC LIMIT 1").fetchone()
            if not snapshot:
                return {}
            rows = conn.execute("SELECT ticker, venue_code, instrument_type, node_id, status FROM effective_listed_symbol "
                                "WHERE snapshot_id=?", (snapshot[0],)).fetchall()
            review = set()
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='classification_review_item'").fetchone():
                review = {row[0] for row in conn.execute("SELECT ticker FROM classification_review_item WHERE status='open'")}
        finally:
            conn.close()
        return {row["ticker"]: {"venue_code": row["venue_code"], "instrument_type": row["instrument_type"],
                                "node_id": row["node_id"], "status": row["status"], "in_review": row["ticker"] in review}
                for row in rows}

    # -- pages
    def status(self) -> dict[str, Any]:
        state = _json_file(self.root / "output" / "full_research_control_plane_background_latest.json") or {}
        alive = recorded_process_alive(state) if state.get("status") not in TERMINAL_RUN_STATES else False
        progress = self._progress(state) if state else None
        return {"generated_at": now(), "run": {**{k: state.get(k) for k in (
                    "run_id", "status", "started_at", "finished_at", "processed_symbols", "technical_errors",
                    "receipt_status", "agent_audit_status", "learning_status", "error")},
                    "process_alive": alive,
                    "stalled": bool(state) and state.get("status") not in TERMINAL_RUN_STATES and not alive},
                "progress": progress, "steps": self._steps(state), "runs": self.runs()[:12],
                "review_open": self._review_open_count()}

    def _progress(self, state: dict[str, Any]) -> dict[str, Any] | None:
        logs = sorted((self.root / "logs").glob("full_research_control_plane_*.out.log"), key=lambda p: p.stat().st_mtime)
        if not logs:
            return None
        log = logs[-1]
        raw = log.read_bytes()
        text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        scanned = sum(1 for line in lines if line.startswith(("[OK]", "[SKIP]", "[OBSERVE]", "[COVERAGE]", "[ERROR]", "[FAIL]")))
        deferred = sum(1 for line in lines if line.startswith("[DEFER]"))
        lanes = self.lanes()
        total = lanes["total"] or None
        to_scan = lanes["to_scan"] if total else None
        eta_minutes = None
        started = state.get("started_at")
        if to_scan and scanned and started and state.get("status") not in TERMINAL_RUN_STATES:
            try:
                elapsed = time.time() - datetime.fromisoformat(started).timestamp()
                if elapsed > 0 and scanned < to_scan:
                    eta_minutes = round((to_scan - scanned) / (scanned / elapsed) / 60)
            except ValueError:
                pass
        return {"log": log.name, "log_updated_at": datetime.fromtimestamp(log.stat().st_mtime, timezone.utc).isoformat(),
                "babis_processed": scanned + deferred, "babis_scanned": scanned, "babis_deferred": deferred,
                "universe_total": total, "babis_to_scan": to_scan, "lanes": lanes["counts"],
                "babis_eta_minutes": eta_minutes, "tail": [line[:200] for line in lines[-12:]]}

    def _steps(self, state: dict[str, Any]) -> dict[str, Any] | None:
        """Per-step timing of the current run, written by the pipeline itself at every step boundary."""
        timings = _json_file(self.root / "output" / "pipeline_step_timings_latest.json")
        if not timings or not state.get("run_id") or timings.get("run_id") != state.get("run_id"):
            return None
        return {"current_step": timings.get("current_step"), "updated_at": timings.get("updated_at"),
                "steps": [{k: step.get(k) for k in ("key", "agent", "started_at", "finished_at", "seconds")}
                          for step in timings.get("steps") or [] if isinstance(step, dict)]}

    def reports(self, run_id: str | None) -> dict[str, Any]:
        """Daily agent reports (written by daily_agent_report.py at the end of every run)."""
        folder = self.root / "output" / "daily_reports"
        names = sorted((p.stem for p in folder.glob("*.md") if p.stem != "latest"),
                       key=lambda name: (folder / f"{name}.md").stat().st_mtime, reverse=True) if folder.is_dir() else []
        chosen = run_id if run_id in names else (names[0] if names else None)
        text = (folder / f"{chosen}.md").read_text(encoding="utf-8") if chosen else None
        return {"reports": names[:60], "run_id": chosen, "markdown": text}

    def trading(self, session: str | None) -> dict[str, Any]:
        """The paper sessions as their own reports wrote them (paper_session_report.py) and the learning
        evaluation's summary. Files only: no broker, no order, nothing computed that the reports did not."""
        folder = self.root / "output" / "paper_session"
        names = sorted((p.stem.rsplit("_", 1)[1] for p in folder.glob("session_report_*.json")
                        if p.stem.rsplit("_", 1)[1].isdigit()), reverse=True) if folder.is_dir() else []
        chosen = session if session in names else (names[0] if names else None)
        history = []
        for name in names[:TRADING_HISTORY_SESSIONS]:
            day = _json_file(folder / f"session_report_{name}.json") or {}
            held = [h.get("result_pct") for h in day.get("held_positions") or [] if h.get("result_pct") is not None]
            history.append({"session": name, "session_date": day.get("session_date"),
                            "spy_open_to_close_pct": day.get("spy_open_to_close_pct"),
                            "entries": (day.get("entries") or {}).get("total"),
                            "closed": (day.get("day_result") or {}).get("positions"),
                            "average_result_pct": (day.get("day_result") or {}).get("average_result_pct"),
                            "winners": (day.get("day_result") or {}).get("winners"),
                            "losers": (day.get("day_result") or {}).get("losers"),
                            "held": len(day.get("held_positions") or []),
                            "held_average_pct": round(sum(held) / len(held), 2) if held else None})
        report = self._trim_report(_json_file(folder / f"session_report_{chosen}.json") if chosen else None)
        evaluation = _json_file(self.root / "output" / "paper_learning" / "evaluation_latest.json") or {}
        learning = {k: evaluation.get(k) for k in ("generated_at", "sessions", "trades", "trades_with_result", "overall",
                                                   "strategies", "exit_reasons", "control_team", "news_shadow",
                                                   "gap_conflict_shadow", "preopen_recheck")} if evaluation else None
        if learning is not None:
            learning["lesson_candidates"] = len(evaluation.get("lesson_candidates") or [])
            # results-journal lessons and paper-trading lessons in shadow (owner 2026-12-07: every new one)
            learning["shadow_lessons"] = (len(evaluation.get("shadow_lessons") or [])
                                          + len(evaluation.get("shadow_follow") or []))
        return {"sessions": names[:TRADING_HISTORY_SESSIONS], "session": chosen, "report": report,
                "history": history, "learning": learning}

    @staticmethod
    def _trim_report(report: dict[str, Any] | None) -> dict[str, Any] | None:
        if not report:
            return None
        report = dict(report)
        koulis = dict(report.get("koulis") or {})
        koulis.pop("approved", None)  # hundreds of intents: the counts are enough here
        report["koulis"] = koulis
        if isinstance(report.get("flip_shadow"), dict):
            report["flip_shadow"] = {k: v for k, v in report["flip_shadow"].items() if k != "cases"}
        if isinstance(report.get("news"), dict):
            news = dict(report["news"])
            news["material_total"] = len(news.get("material") or [])
            news["material"] = (news.get("material") or [])[:TRADING_NEWS_ROWS]
            news.pop("unknown_symbols", None)
            report["news"] = news
        return report

    def trading_live(self, today: date | None = None) -> dict[str, Any]:
        """Today's session while it runs: the same report the evening writes, built now from the files the session
        keeps rewriting (paper_session_report.build, no price or broker read, so SPY and the wait cost stay unknown
        until the close), with how fresh each file is. Rebuilt only when one of the files changed."""
        import paper_session_report as psr

        today = today or psr.session_today()  # the New York session, as the report counts it (code review 2026-11-20)
        out = self.root / "output"
        sources, stamps = [], []
        for key, label, relative in LIVE_SOURCES:
            path = out / relative
            try:
                changed = path.stat().st_mtime
            except OSError:
                changed = None
            stamps.append(changed)
            moment = None if changed is None else datetime.fromtimestamp(changed).astimezone()
            sources.append({"key": key, "label": label, "updated_at": moment.isoformat() if moment else None,
                            "today": bool(moment and moment.astimezone(psr.NEW_YORK).date() == today),
                            # written once a day (the check, the gate) or rewritten all session long
                            "continuous": key not in ("preopen", "koulis")})
        journal = out / "paper_session" / f"actions_{today:%Y%m%d}.jsonl"
        try:
            stamps.append(journal.stat().st_mtime)
        except OSError:
            stamps.append(None)
        key = (today.isoformat(), tuple(stamps))
        with self._lock:
            cached = self._live_cache
        if cached and cached[0] == key:
            body = cached[1]
        else:
            active = any(s["today"] for s in sources)
            body = {"session_date": today.isoformat(), "active": active, "report": None, "miltos": None, "monitors": {}}
            if active:
                body["report"] = self._trim_report(psr.build(out, today, None))
                miltos = psr._today(_json_file(out / "miltos_entry_stalker_latest.json"), today, "run_timestamp")
                if miltos:
                    body["miltos"] = {k: miltos.get(k) for k in (
                        "run_timestamp", "entry_window_open", "entry_window_finished", "entry_window_reason",
                        "checked_count", "submitted_count", "still_waiting_count", "skipped_count", "failed_count")}
                    body["miltos"]["still_waiting"] = (miltos.get("still_waiting") or [])[:200]
                for name in ("yankos_position_monitor", "periklis_position_monitor", "multi_day_monitor"):
                    monitor = psr._today(_json_file(out / f"{name}_latest.json"), today, "run_timestamp")
                    if monitor:
                        body["monitors"][name] = {k: monitor.get(k) for k in (
                            "run_timestamp", "positions", "monitored_openings", "holds_count", "actions_count",
                            "remaining_active_count", "market_shock_today")}
            with self._lock:
                self._live_cache = (key, body)
        return {**body, "sources": sources, "read_at": datetime.now().astimezone().isoformat()}

    def logo(self, assets: Path) -> tuple[bytes, str]:
        for name, content_type in LOGO_LOCAL:
            path = assets / name
            try:
                if path.is_file() and path.stat().st_size <= LOGO_MAX_BYTES:
                    return path.read_bytes(), content_type
            except OSError:
                continue
        return (assets / LOGO_DEFAULT[0]).read_bytes(), LOGO_DEFAULT[1]

    def lanes(self) -> dict[str, Any]:
        """Where each routed symbol goes: scanned by Babis, on its issuer's card, or in a separate lane."""
        path = self.root / "output" / "all_listed_universe_routes_latest.json"
        try:
            key = path.stat().st_mtime_ns
        except OSError:
            return {"total": 0, "to_scan": 0, "counts": {}, "by_ticker": {}}
        with self._lock:
            cached = self._lanes_cache
            if cached and cached[0] == key:
                return cached[1]
        rows = (_json_file(path) or {}).get("routes") or []
        by_ticker = {}
        for row in rows:
            if row.get("defer_market_scan"):
                by_ticker[str(row.get("ticker"))] = {"lane": row.get("separate_lane") or "issuer_card",
                                                     "issuer_ticker": row.get("issuer_ticker")}
        counts: dict[str, int] = {}
        for item in by_ticker.values():
            counts[item["lane"]] = counts.get(item["lane"], 0) + 1
        result = {"total": len(rows), "to_scan": len(rows) - len(by_ticker), "counts": counts, "by_ticker": by_ticker}
        with self._lock:
            self._lanes_cache = (key, result)
        return result

    def _review_open_count(self) -> int | None:
        path = self.root / "data" / "research_registry.db"
        if not path.exists():
            return None
        conn = read_only(path)
        try:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='classification_review_item'").fetchone():
                return 0
            return conn.execute("SELECT COUNT(*) FROM classification_review_item WHERE status='open'").fetchone()[0]
        finally:
            conn.close()

    def symbols(self, run_id: str | None) -> dict[str, Any]:
        run = self.run_records(run_id)
        registry = self.registry_nodes()
        rows = []
        for ticker, rec in run["records"].items():
            reg = registry.get(ticker) or {}
            node = reg.get("node_id")
            sector = node.split(".")[0] if node else None
            trader = lambda items: next((i.get("signal_verdict") for i in items if i), None)  # noqa: E731
            rows.append({
                "ticker": ticker, "company": rec.get("company"),
                "sector": sector, "sector_label": self.label(sector), "node_id": node, "node_label": self.label(node),
                "classification_status": reg.get("status"), "in_review": reg.get("in_review", False),
                "rank": rec["babis"].get("rank"), "attention": rec["babis"].get("fundamental_attention_score"),
                "giannis_tier": rec["giannis"].get("giannis_tier"), "giannis_score": rec["giannis"].get("score_final"),
                "risk": rec["giannis"].get("risk_level"),
                "petros_verdict": rec["petros"].get("petros_verdict"), "petros_score": rec["petros"].get("petros_score"),
                "yankos": trader(rec["other_agents"].get("yankos") or []),
                "periklis": trader(rec["other_agents"].get("periklis") or []),
            })
        return {"run_id": run["run_id"], "audit_status": run["audit_status"], "coverage": run["coverage"], "rows": rows}

    def symbol(self, ticker: str, run_id: str | None) -> dict[str, Any]:
        ticker = ticker.upper()
        run = self.run_records(run_id)
        record = run["records"].get(ticker)
        registry = self.registry_nodes().get(ticker) or {}
        node = registry.get("node_id")
        path = [node.rsplit(".", i)[0] for i in range(node.count("."), -1, -1)] if node else []
        return {"run_id": run["run_id"], "ticker": ticker, "record": record,
                "classification": {**registry, "path": [{"id": n, "label": self.label(n)} for n in path],
                                   "review": self._review_item(ticker)},
                "instruments": self._instrument_links(ticker),
                "lane": self._lane_with_mergers(ticker),
                "history": self._history(ticker)}

    def _lane_with_mergers(self, ticker: str) -> dict[str, Any] | None:
        lane = self.lanes()["by_ticker"].get(ticker)
        if lane and lane.get("lane") == "spac_lane":
            from datetime import date
            from spac_watch import merger_filings

            found = merger_filings([ticker], until=date.today(),
                                   sec_tickers=self.root / "cache" / "sec_company_tickers_exchange.json",
                                   registry_db=self.root / "data" / "research_registry.db")
            lane = {**lane, "merger_filings": found.get(ticker, [])}
        return lane

    def _instrument_links(self, ticker: str) -> dict[str, Any] | None:
        """Warrants/preferreds/units/rights of this company, or the company this instrument belongs to."""
        path = self.root / "data" / "research_registry.db"
        if not path.exists():
            return None
        from research_registry.instrument_links import links_for

        conn = read_only(path)
        try:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='instrument_parent_link'").fetchone():
                return None
            return links_for(conn, ticker)
        finally:
            conn.close()

    def _review_item(self, ticker: str) -> dict[str, Any] | None:
        path = self.root / "data" / "research_registry.db"
        if not path.exists():
            return None
        conn = read_only(path)
        try:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='classification_review_item'").fetchone():
                return None
            row = conn.execute("SELECT * FROM classification_review_item WHERE ticker=? ORDER BY status='open' DESC LIMIT 1",
                               (ticker,)).fetchone()
        finally:
            conn.close()
        return self._review_row(row) if row else None

    def _review_row(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["votes"] = json.loads(item.pop("votes_json") or "[]")
        item["advisory_votes"] = json.loads(item.pop("advisory_json") or "[]")
        for vote in item["votes"] + item["advisory_votes"]:
            vote["label"] = self.label(vote.get("node"))
        item["current_label"] = self.label(item.get("current_node"))
        import jarvis_classify

        suggestion = jarvis_classify.suggest(item)  # Jarvis's homework (owner 2026-11-17); applying is the owner's click
        suggestion["label"] = self.label(suggestion.get("node"))
        item["suggestion"] = suggestion
        return item

    def _history(self, ticker: str) -> dict[str, Any]:
        path = self.root / "data" / "market_intel.db"
        if not path.exists():
            return {}
        conn = read_only(path)
        try:
            setups = [dict(r) for r in conn.execute(
                "SELECT id, run_id, source_run_timestamp, observed_at, baseline_price, giannis_score, giannis_tier, risk_level "
                "FROM candidate_setups WHERE ticker=? ORDER BY observed_at DESC LIMIT 60", (ticker,))]
            outcomes = []
            if setups:
                marks = ",".join("?" for _ in setups)
                outcomes = [dict(r) for r in conn.execute(
                    f"SELECT setup_id, horizon_days, price_session_date, price, return_pct FROM price_outcomes "
                    f"WHERE setup_id IN ({marks}) ORDER BY price_session_date", [s["id"] for s in setups])]
            petros = [dict(r) for r in conn.execute(
                "SELECT source_run_timestamp, petros_score, petros_verdict, confidence FROM petros_decisions "
                "WHERE ticker=? ORDER BY source_run_timestamp DESC LIMIT 60", (ticker,))]
            signals = [dict(r) for r in conn.execute(
                "SELECT agent_name, run_id, source_run_timestamp, signal_verdict, trade_direction, signal_score "
                "FROM strategy_signals WHERE ticker=? ORDER BY source_run_timestamp DESC LIMIT 60", (ticker,))]
        except sqlite3.Error:
            return {}
        finally:
            conn.close()
        return {"setups": setups, "outcomes": outcomes, "petros": petros, "signals": signals}

    def sectors(self) -> dict[str, Any]:
        registry = self.registry_nodes()
        counts: dict[str, dict[str, int]] = {}
        for row in registry.values():
            if row["instrument_type"] not in ("equity_candidate", "adr_candidate"):
                continue
            node = row["node_id"]
            if not node:
                counts.setdefault("_unknown", {"total": 0, "approved": 0, "in_review": 0})["total"] += 1
                continue
            parts = node.split(".")
            for depth in range(1, len(parts) + 1):
                key = ".".join(parts[:depth])
                entry = counts.setdefault(key, {"total": 0, "approved": 0, "in_review": 0})
                entry["total"] += 1
                entry["approved"] += row["status"] == "approved_provisional"
                entry["in_review"] += bool(row["in_review"])
        tax_nodes = self.taxonomy()[1]
        tree = [{"id": node, "label": info[5], "parent": info[3], "level": info[4], **counts.get(node, {"total": 0, "approved": 0, "in_review": 0})}
                for node, info in sorted(tax_nodes.items())]
        return {"nodes": tree, "unknown": counts.get("_unknown", {}).get("total", 0)}

    def sector_members(self, node: str) -> dict[str, Any]:
        registry = self.registry_nodes()
        members = sorted(t for t, r in registry.items() if r["node_id"] and (r["node_id"] == node or r["node_id"].startswith(node + "."))
                         and r["instrument_type"] in ("equity_candidate", "adr_candidate"))
        return {"node": node, "label": self.label(node), "tickers": members}

    def agents(self) -> dict[str, Any]:
        result: dict[str, Any] = {"registered": [], "queues": [], "learning": [], "models": []}
        registry = self.root / "data" / "research_registry.db"
        if registry.exists():
            conn = read_only(registry)
            try:
                result["registered"] = [dict(r) for r in conn.execute(
                    "SELECT agent_id, agent_type, owned_sector, status, activated_at FROM ecosystem_agent_registration ORDER BY agent_type, agent_id")]
                result["queues"] = [dict(r) for r in conn.execute(
                    "SELECT agent_id, status, COUNT(*) AS items FROM sector_analysis_queue GROUP BY agent_id, status ORDER BY agent_id, items DESC")]
            except sqlite3.Error:
                pass
            finally:
                conn.close()
        intel = self.root / "data" / "market_intel.db"
        if intel.exists():
            conn = read_only(intel)
            try:
                result["learning"] = self._learning(conn, intel)
                with self._lock:
                    counted = self._learning_cache[2] if self._learning_cache else None
                result["learning_counted_at"] = (datetime.fromtimestamp(counted, timezone.utc).isoformat()
                                                 if counted else None)
                result["models"] = [dict(r) for r in conn.execute(
                    "SELECT agent_id, task_id, model_version, state, training_rows, updated_at FROM agent_model_registry ORDER BY updated_at DESC")]
            except sqlite3.Error:
                pass
            finally:
                conn.close()
        audit = _json_file(self.root / "output" / "research_only_audit_latest.json") or {}
        result["audit"] = {k: audit.get(k) for k in ("run_id", "status", "generated_at")}
        return result

    def _learning(self, conn: sqlite3.Connection, path: Path) -> list[dict[str, Any]]:
        """Episodes and outcomes per agent. The episode rows carry whole JSON documents (half a million of them, a
        44 GB file), so only the indexes are read: the count and the latest observation from the agent index; the
        outcomes by matching three index scans in memory (outcome -> episode_id -> rowid -> agent_id), never a join
        that reads the table (2026-11-18: the join took 153 s, the scans 7 s, same counts). The answer is kept until
        the file changes, and while the nightly keeps changing it, for LEARNING_REFRESH_SECONDS at least."""
        stat = path.stat()
        key = (stat.st_mtime_ns, stat.st_size)
        with self._lock:
            cached = self._learning_cache
        if cached and (cached[0] == key or self._clock() - cached[2] < LEARNING_REFRESH_SECONDS):
            return cached[1]
        rows = {r["agent_id"]: {"agent_id": r["agent_id"], "episodes": r["episodes"], "outcomes": 0,
                                "last_recorded": r["last_observed"]} for r in conn.execute(
            "SELECT agent_id, COUNT(*) AS episodes, MAX(observed_at) AS last_observed "
            "FROM agent_learning_episodes GROUP BY agent_id")}
        agent_by_rowid = {row[1]: row[0] for row in conn.execute("SELECT agent_id, rowid FROM agent_learning_episodes")}
        rowid_by_episode = {row[0]: row[1] for row in conn.execute("SELECT episode_id, rowid FROM agent_learning_episodes")}
        for (episode_id,) in conn.execute("SELECT episode_id FROM agent_learning_outcomes"):
            agent = agent_by_rowid.get(rowid_by_episode.get(episode_id))
            if agent in rows:
                rows[agent]["outcomes"] += 1
        learning = sorted(rows.values(), key=lambda r: -r["episodes"])
        with self._lock:
            self._learning_cache = (key, learning, self._clock())
        return learning

    def review(self) -> dict[str, Any]:
        path = self.root / "data" / "research_registry.db"
        if not path.exists():
            return {"items": []}
        conn = read_only(path)
        try:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='classification_review_item'").fetchone():
                return {"items": []}
            items = [self._review_row(r) for r in conn.execute(
                "SELECT * FROM classification_review_item WHERE status='open' ORDER BY reason, ticker")]
        finally:
            conn.close()
        return {"items": items}

    def taxonomy_nodes(self) -> dict[str, Any]:
        return {"nodes": [{"id": n, "label": info[5], "level": info[4]} for n, info in sorted(self.taxonomy()[1].items())]}

    def jarvis(self, day: str | None) -> dict[str, Any]:
        """Jarvis's page: a day's report (the latest when the day is missing or malformed), the open proposals and the
        chat so far. Read-only."""
        import jarvis
        import jarvis_chat
        import jarvis_state

        folder = self.root / "output" / "jarvis"
        dates = sorted((p.stem[len("report_"):] for p in folder.glob("report_*.md")
                        if JARVIS_DAY.match(p.stem[len("report_"):])), reverse=True)
        path = folder / f"report_{day}.md" if day and JARVIS_DAY.match(day) and day in dates else folder / "report_latest.md"
        report = path.read_text(encoding="utf-8") if path.is_file() else None
        db = self.root / "data" / "jarvis" / "proposals.sqlite3"
        proposals: list[dict[str, Any]] = []
        if db.exists():
            conn = jarvis_state.connect(db)
            try:
                proposals = jarvis_state.open_proposals(conn, session_date=dates[0] if dates else "",
                                                        sessions_since=jarvis.sessions_since(self.root))
                import jarvis_tiers

                for item in proposals:  # every proposal is REVIEW: the owner's decision (owner 2026-11-17)
                    item["tier"] = jarvis_tiers.tier_for(str(item.get("source")))
            finally:
                conn.close()
        chat = jarvis_chat.history(JARVIS_CHAT_TURNS, path=self.root / "data" / "jarvis" / "chat.sqlite3")
        import jarvis_owner

        owner = jarvis_owner.story(jarvis_owner.pending(self.root))  # what waits for the owner (owner 2026-11-17)
        results = self.root / "output" / "results_today_latest.md"  # the last reading, before today's report exists
        return {"report_md": report, "day": path.stem[len("report_"):], "dates": dates, "proposals": proposals,
                "chat": chat, "owner": owner,
                "results_md": results.read_text(encoding="utf-8") if results.is_file() else None}

    def pending(self) -> dict[str, Any]:
        """What each agent's desk has open (owner 2026-12-28). Read-only: the answers go to the desk's conversation."""
        import pending_board

        return pending_board.read(self.root)

    def health(self, today: date | None = None) -> dict[str, Any]:
        """The strip at the top of every page (owner 2026-11-18): the nightly run, today's session files, Ollama and
        what waits for the owner. Light and read-only: file stamps, the run state and one local Ollama probe."""
        today = today or date.today()
        state = _json_file(self.root / "output" / "full_research_control_plane_background_latest.json") or {}
        alive = recorded_process_alive(state) if state.get("status") not in TERMINAL_RUN_STATES else False
        progress = self._progress(state) if state and alive else None
        stamps = []
        for key, _label, relative in LIVE_SOURCES:
            try:
                stamps.append((key, (self.root / "output" / relative).stat().st_mtime))
            except OSError:
                continue
        written_today = [(key, moment) for key, moment in stamps if datetime.fromtimestamp(moment).date() == today]
        last = max((moment for _key, moment in written_today), default=None)
        return {"generated_at": now(),
                "run": {"run_id": state.get("run_id"), "status": state.get("status"), "process_alive": alive,
                        "finished_at": state.get("finished_at"),
                        "stalled": bool(state) and state.get("status") not in TERMINAL_RUN_STATES and not alive},
                "step": (self._steps(state) or {}).get("current_step") if alive else None,
                "progress": {k: (progress or {}).get(k) for k in ("babis_scanned", "babis_to_scan", "babis_eta_minutes")}
                if progress else None,
                "session": {"files_today": len(written_today),
                            "last_write": datetime.fromtimestamp(last).astimezone().isoformat() if last else None,
                            "fresh": bool(last and time.time() - last <= LIVE_FRESH_SECONDS
                                          and any(key not in ("preopen", "koulis") for key, _m in written_today))},
                "ollama": self._ollama_probe(), "review_open": self._review_open_count(),
                "pending_waiting": self.pending()["waiting"]}

    def today(self, today: date | None = None) -> dict[str, Any]:
        """The home page (owner 2026-11-18): what waits for the owner, how the paper sessions went, what runs.
        Everything comes from files the ecosystem already writes; positions without a result or a stop stay
        unknown and are counted as such, never as zero."""
        import jarvis_owner

        today = today or date.today()
        trading = self.trading(None)
        report = trading.get("report") or {}
        held = report.get("held_positions") or []
        measurable = [h for h in held if h.get("result_pct") is not None and h.get("stop_pct")]
        near = sorted(({"ticker": h.get("ticker"), "agent": h.get("agent"), "direction": h.get("direction"),
                        "playbook": h.get("playbook"), "result_pct": h["result_pct"], "stop_pct": h["stop_pct"],
                        "room_pct": round(h["stop_pct"] + h["result_pct"], 2),
                        "used_pct": round(100 * -h["result_pct"] / h["stop_pct"])}
                       for h in measurable if h["result_pct"] < 0), key=lambda row: row["room_pct"])[:TODAY_NEAR_STOP_ROWS]
        horizon = today.toordinal() + TODAY_EXPIRY_DAYS
        expiring = []
        for h in held:
            try:
                expires = date.fromisoformat(str(h.get("expires")))
            except ValueError:
                continue
            if expires.toordinal() <= horizon:
                expiring.append({k: h.get(k) for k in ("ticker", "agent", "direction", "result_pct", "sessions_held",
                                                       "horizon_sessions", "expires")})
        expiring.sort(key=lambda row: str(row["expires"]))
        groups: dict[tuple[str, str], dict[str, Any]] = {}
        for h in held:
            group = groups.setdefault((str(h.get("agent")), str(h.get("direction"))),
                                      {"agent": h.get("agent"), "direction": h.get("direction"), "positions": 0,
                                       "known": 0, "_sum": 0.0})
            group["positions"] += 1
            if h.get("result_pct") is not None:
                group["known"] += 1
                group["_sum"] += h["result_pct"]
        held_groups = [{**{k: v for k, v in g.items() if k != "_sum"},
                        "mean_pct": round(g["_sum"] / g["known"], 2) if g["known"] else None}
                       for g in sorted(groups.values(), key=lambda g: -g["positions"])]
        history = [{"session_date": h.get("session_date"), "average_result_pct": h.get("average_result_pct"),
                    "spy_open_to_close_pct": h.get("spy_open_to_close_pct"),
                    "excess_pct": (round(h["average_result_pct"] - h["spy_open_to_close_pct"], 2)
                                   if h.get("average_result_pct") is not None and h.get("spy_open_to_close_pct") is not None
                                   else None)}
                   for h in (trading.get("history") or [])[:TODAY_HISTORY_SESSIONS]]
        koulis = report.get("koulis") or {}
        reasons = sorted((koulis.get("blocked_reasons") or {}).items(), key=lambda kv: -kv[1])
        market = _json_file(self.root / "output" / "market_state_latest.json") or {}
        jarvis_pass = _json_file(self.root / "output" / "jarvis" / "report_latest.json") or {}
        sections = jarvis_pass.get("sections") or {}
        checks = [{k: c.get(k) for k in ("title", "state", "verdict", "detail")}
                  for c in (sections.get("checks") or {}).get("results") or [] if isinstance(c, dict)]
        status = self.status()
        status.pop("runs", None)
        return {"generated_at": now(), "status": status,
                "owner": jarvis_owner.pending(self.root), "review": self.review_lanes(),
                "pending": {"waiting": self.pending()["waiting"]},
                "jarvis": {"day": jarvis_pass.get("day"), "kind": jarvis_pass.get("kind"),
                           "finished_at": jarvis_pass.get("finished_at"), "problems": jarvis_pass.get("problems"),
                           "problem_lines": jarvis_pass.get("problem_lines") or [], "checks": checks},
                "session": {"session_date": report.get("session_date"), "spy_open_to_close_pct": report.get("spy_open_to_close_pct"),
                            "day_result": report.get("day_result"), "entries": (report.get("entries") or {}).get("total"),
                            "koulis": {"approved": koulis.get("approved_count"), "blocked": koulis.get("blocked_count"),
                                       "top_reason": reasons[0] if reasons else None},
                            "preopen_watch": ((report.get("preopen") or {}).get("counts") or {}).get("demoted_to_watch")},
                "learning": (trading.get("learning") or {}).get("overall"),
                "held": {"positions": len(held), "with_result": sum(1 for h in held if h.get("result_pct") is not None),
                         "mean_pct": (round(sum(h["result_pct"] for h in held if h.get("result_pct") is not None)
                                            / sum(1 for h in held if h.get("result_pct") is not None), 2)
                                      if any(h.get("result_pct") is not None for h in held) else None),
                         "near_stop": near, "expiring": expiring, "groups": held_groups},
                "history": history,
                "market": {k: market.get(k) for k in ("session", "trend", "mood", "participation", "appetite", "rewards",
                                                      "changes", "agents_candidates")} if market else None}

    def review_lanes(self) -> dict[str, Any]:
        """The review desk in three lanes (owner 2026-11-18): a strong suggestion, a weak one, none."""
        lanes = {"strong": 0, "weak": 0, "none": 0}
        reasons: dict[str, int] = {}
        items = self.review()["items"]
        for item in items:
            suggestion = item.get("suggestion") or {}
            lane = "none" if not suggestion.get("decision") else "strong" if suggestion.get("confidence") == "strong" else "weak"
            lanes[lane] += 1
            reasons[item.get("reason") or "unknown"] = reasons.get(item.get("reason") or "unknown", 0) + 1
        return {"open": len(items), "lanes": lanes, "reasons": reasons}


# ---------------------------------------------------------------- actions


class Actions:
    """The only things the page can change. Each call is appended to the audit log."""

    def __init__(self, root: Path = ROOT, launcher: Any = None, chat_client: Any = None, ollama_starter: Any = None):
        self.root = root
        self.launcher = launcher or self._launch_detached
        self._lock = threading.Lock()
        self._chat_client = chat_client
        self._ollama_starter = ollama_starter

    def jarvis_decision(self, payload: dict[str, Any]) -> dict[str, Any]:
        """The owner's yes / no / later on a Jarvis proposal, recorded in Jarvis's own store. Nothing is applied here:
        a "yes" on a proposal with a lesson action is carried out by Jarvis's next pass (owner 2026-11-18,
        ``jarvis_decisions``); any other "yes" is done with Claude, with tests."""
        import jarvis
        import jarvis_state

        pid = str(payload.get("proposal_id") or "")
        decision = str(payload.get("decision") or "")
        note = str(payload.get("note") or "")[:500]
        with self._lock:
            conn = jarvis_state.connect(self.root / "data" / "jarvis" / "proposals.sqlite3")
            try:
                result = jarvis_state.decide(conn, pid, decision, note=note, session_date=jarvis.ny_today().isoformat())
            finally:
                conn.close()
        self.log("jarvis_decision", payload, result)
        return result

    def _searcher(self) -> Any:
        """Search by meaning over the ecosystem's reports (owner 2026-11-17); the index catches up on changed files
        within a short budget before each question. None in tests that inject their own chat client."""
        if self._chat_client is not None and not isinstance(self._chat_client, __import__("jarvis_chat").OllamaClient):
            return None
        import jarvis_search

        embedder = jarvis_search.OllamaEmbedder()

        def search(question: str) -> list[dict[str, Any]]:
            jarvis_search.build(self.root, embedder, budget_seconds=30)
            return jarvis_search.search(question, self.root, embedder, k=3)
        return search

    def jarvis_chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        import jarvis_chat
        import jarvis_tiers

        question = str(payload.get("question") or "").strip()
        if not question or len(question) > JARVIS_QUESTION_MAX:
            raise ValueError(f"the question must have 1-{JARVIS_QUESTION_MAX} characters")
        if self._chat_client is None:
            self._chat_client = jarvis_chat.OllamaClient(jarvis_chat.load_config(ROOT / "jarvis_config.json"))
        config = jarvis_chat.load_config(ROOT / "jarvis_config.json")
        result = jarvis_chat.answer(question, root=self.root, client=self._chat_client,
                                    max_total_chars=jarvis_tiers.effective(  # AUTO tier (owner 2026-11-17)
                                        self.root, "max_total_chars", int(config.get("max_total_chars") or 1800)),
                                    start_ollama=self._ollama_starter or JARVIS_OLLAMA_STARTER,
                                    searcher=self._searcher())
        jarvis_chat.save_turn(question, result, path=self.root / "data" / "jarvis" / "chat.sqlite3")
        self.log("jarvis_chat", {"question": question}, {"ollama": result["ollama"], "sources": result["sources"],
                                                          "ollama_started": result.get("ollama_started", False)})
        return result

    def log(self, action: str, payload: dict[str, Any], result: dict[str, Any]) -> None:
        path = self.root / "data" / "control_center" / "actions.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": now(), "action": action, "request": payload, "result": result},
                                    ensure_ascii=False) + "\n")

    def review_decision(self, payload: dict[str, Any]) -> dict[str, Any]:
        from research_registry.classification_reassessment import owner_decision
        from research_registry.core import connect

        venue, ticker = str(payload.get("venue_code") or ""), str(payload.get("ticker") or "").upper()
        choice = payload.get("decision")
        if choice not in {"choose", "confirm"} or not venue or not ticker:
            raise ValueError("decision must be 'choose' or 'confirm' with venue_code and ticker")
        node = str(payload.get("node") or "") if choice == "choose" else None
        with self._lock:
            db = connect(self.root / "data" / "research_registry.db")
            try:
                result = owner_decision(db, venue, ticker, node=node, note=str(payload.get("note") or ""),
                                        jobs_root=self.root / "data" / "babis_reassessment",
                                        batches_root=self.root / "data" / "classification_batches")
            finally:
                db.close()
        self.log("review_decision", payload, result)
        return result

    def start_research_run(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            state = _json_file(self.root / "output" / "full_research_control_plane_background_latest.json") or {}
            if state.get("status") and state.get("status") not in TERMINAL_RUN_STATES and recorded_process_alive(state):
                raise ValueError(f"A research run is already active: {state.get('run_id')}")
            launcher = self.root / "start_full_research_with_notify.ps1"
            if not launcher.is_file():
                raise ValueError("Launcher is missing")
            pid = self.launcher(launcher)
        result = {"status": "launched", "launcher_pid": pid, "research_only": True}
        self.log("start_research_run", payload, result)
        return result

    def _launch_detached(self, launcher: Path) -> int:
        # NEW_PROCESS_GROUP | NO_WINDOW. Not DETACHED_PROCESS: windowless PowerShell 5.1 started
        # detached with its standard streams closed exits at once with code 0 without running the
        # script (found 2026-10-01: the start button did nothing). NO_WINDOW gives it a hidden console.
        flags = LAUNCH_FLAGS
        process = subprocess.Popen(
            [r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", str(launcher)], cwd=str(self.root), creationflags=flags, close_fds=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return process.pid


# ---------------------------------------------------------------- HTTP


def make_handler(views: Views, actions: Actions, token: str, port: int, assets: Path = ASSETS):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    allowed_origins = {f"http://{host}" for host in allowed_hosts}
    get_routes = {
        "/api/status": lambda q: views.status(),
        "/api/health": lambda q: views.health(),
        "/api/today": lambda q: views.today(),
        "/api/runs": lambda q: {"runs": views.runs()},
        "/api/symbols": lambda q: views.symbols(q.get("run")),
        "/api/sectors": lambda q: views.sectors(),
        "/api/agents": lambda q: views.agents(),
        "/api/review": lambda q: views.review(),
        "/api/taxonomy": lambda q: views.taxonomy_nodes(),
        "/api/reports": lambda q: views.reports(q.get("run")),
        "/api/trading": lambda q: views.trading(q.get("session")),
        "/api/trading/live": lambda q: views.trading_live(),
        "/api/jarvis": lambda q: views.jarvis(q.get("day")),
        "/api/pending": lambda q: views.pending(),
    }
    post_routes = {
        "/api/actions/review-decision": actions.review_decision,
        "/api/actions/start-research-run": actions.start_research_run,
        "/api/actions/jarvis-decision": actions.jarvis_decision,
        "/api/actions/jarvis-chat": actions.jarvis_chat,
    }

    class Handler(BaseHTTPRequestHandler):
        server_version = "ControlCenter"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:  # keep the console quiet
            return

        def _headers(self, status: int, content_type: str, length: int) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                             "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()

        def _json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self._headers(status, "application/json; charset=utf-8", len(body))
            self.wfile.write(body)

        def _host_ok(self) -> bool:
            if self.headers.get("Host") not in allowed_hosts:
                self._json(HTTPStatus.FORBIDDEN, {"error": "host not allowed"})
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            if not self._host_ok():
                return
            parsed = urlparse(self.path)
            query = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
            try:
                if parsed.path in STATIC:
                    name, content_type = STATIC[parsed.path]
                    body = (assets / name).read_bytes()
                    if name == "index.html":
                        body = body.replace(b"__SESSION_TOKEN__", token.encode("ascii"))
                    self._headers(HTTPStatus.OK, content_type, len(body))
                    self.wfile.write(body)
                elif parsed.path == "/logo":
                    body, content_type = views.logo(assets)
                    self._headers(HTTPStatus.OK, content_type, len(body))
                    self.wfile.write(body)
                elif parsed.path in get_routes:
                    self._json(HTTPStatus.OK, get_routes[parsed.path](query))
                elif parsed.path.startswith("/api/symbol/"):
                    self._json(HTTPStatus.OK, views.symbol(unquote(parsed.path[len("/api/symbol/"):]), query.get("run")))
                elif parsed.path.startswith("/api/sector/"):
                    self._json(HTTPStatus.OK, views.sector_members(unquote(parsed.path[len("/api/sector/"):])))
                else:
                    self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - shown to the local owner, never raised
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": type(exc).__name__ + ": " + str(exc)[:300]})

        def do_POST(self) -> None:  # noqa: N802
            if not self._host_ok():
                return
            parsed = urlparse(self.path)
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                self.close_connection = True
                self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "body too large"})
                return
            raw = self.rfile.read(length)  # always drained, so a refusal never resets the socket
            if parsed.path not in post_routes:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            if self.headers.get("Origin") not in allowed_origins:
                self._json(HTTPStatus.FORBIDDEN, {"error": "origin not allowed"})
                return
            if not secrets.compare_digest(self.headers.get("X-Control-Token") or "", token):
                self._json(HTTPStatus.FORBIDDEN, {"error": "missing or wrong session token"})
                return
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "JSON body required"})
                return
            try:
                payload = json.loads(raw or b"{}")
                if not isinstance(payload, dict):
                    raise ValueError("JSON object required")
                self._json(HTTPStatus.OK, post_routes[parsed.path](payload))
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": type(exc).__name__ + ": " + str(exc)[:300]})

        def do_PUT(self) -> None:  # noqa: N802
            self._json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method not allowed"})

        do_DELETE = do_PATCH = do_OPTIONS = do_PUT  # no CORS preflight is ever answered

    return Handler


class ControlCenterServer(ThreadingHTTPServer):
    """The local server; between requests it lets an unused run leave memory."""

    def __init__(self, address: tuple[str, int], handler: Any, views: Views):
        self.views = views
        super().__init__(address, handler)

    def service_actions(self) -> None:
        super().service_actions()
        self.views.release_idle_run()


def serve(port: int = DEFAULT_PORT, *, open_browser: bool = True) -> None:
    token = secrets.token_urlsafe(32)
    views = Views()
    server = ControlCenterServer((HOST, port), make_handler(views, Actions(), token, port), views)
    url = f"http://127.0.0.1:{port}/"
    print(f"Κέντρο Ελέγχου: {url} (μόνο τοπικά, Ctrl+C για τερματισμό)")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    serve(args.port, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
