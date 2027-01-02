"""Rehearse the afternoon session without sending any order (owner's yes 2026-12-16).

    .\\.venv-next\\Scripts\\python.exe -m rehearsal.run                          # every day below
    .\\.venv-next\\Scripts\\python.exe -m rehearsal.run --scenario early_close

Days: normal, early_close (2026-12-24), holiday (2026-12-25), broken_registry (the file of held positions is damaged),
orders_stopped (the checks before the orders fail) and restart (the computer restarts at 12:00 and the session is started
again). Each takes 7 to 12 minutes, the holiday less than one.

It copies this checkout to a temporary folder, with a few candidates and held positions of the last finished nightly,
and runs the real start_trader_afternoon_session.ps1 there, with everything it starts. A fake broker answers on
127.0.0.1 and a fast clock plays the day. The copy has no .env and its own Python, whose guard (guard.py) refuses every
other connection and every write in the live folder. The result is judged and written to output/rehearsal/.

Exit code 0: every check passed. 1: a check failed. 2: not started (too close to the real session, no nightly data)."""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import date, datetime, time as clock_time, timedelta
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any
from zoneinfo import ZoneInfo

from rehearsal.fake_broker import Broker, serve
import trading_clock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = "start_trader_afternoon_session.ps1"
NY, ATHENS = trading_clock.EASTERN, ZoneInfo("Europe/Athens")
AGENTS = ("yankos", "periklis")
DROP_AT, DROP_SHARE = "11:00", 0.4
LEFTOVER_SHARES = 3.0
LAST_START = clock_time(13, 30)  # Athens, weekdays: the real session starts at 15:00
LIVE_WORDS = (SCRIPT, "start_trader_paper_trading_today", "alpaca_multi_day_monitor", "alpaca_paper_position_monitor",
              "miltos_entry_stalker")
SCENARIOS = {"normal": None, "early_close": date(2026, 12, 24), "holiday": date(2026, 12, 25),
             # normal days on which something breaks: the file of held positions is damaged; the broker answers nothing
             # about the account from 09:34, so the orders are stopped; the computer restarts at 12:00
             "broken_registry": None, "orders_stopped": None, "restart": None}
RESTART_AT = "12:00"
LIMIT_MINUTES = 35


@dataclass
class Plan:
    """What the rehearsal puts in, so that the judge knows what must come out."""
    day: date
    run_id: str
    prices: dict[str, float] = field(default_factory=dict)
    trends: dict[str, int] = field(default_factory=dict)
    held: dict[str, float] = field(default_factory=dict)  # registered positions: shares
    dropping: str = ""
    drop_at: str = DROP_AT
    leftover: str = ""

    @property
    def close(self) -> datetime | None:
        hours = trading_clock.session(self.day)
        return None if hours is None else hours[1].to_pydatetime()


# ------------------------------------------------------------------ before


def not_now(now: datetime, processes: list[str], lock: Path) -> str | None:
    """Why a rehearsal must not start now. The real launcher looks for monitors by name and would take a rehearsal's
    monitor for its own, so the two must never run at the same time."""
    if any(word in line for line in processes for word in LIVE_WORDS):
        return "a trading session or one of its monitors is running"
    if held(lock):
        return "the afternoon session holds its lock"
    local = now.astimezone(ATHENS)
    if local.weekday() < 5 and local.time() >= LAST_START:
        return "less than 90 minutes before today's 15:00 session, or it has begun"
    return None


def held(lock: Path) -> bool:
    try:
        with lock.open("r+b"):
            return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def process_lines() -> list[str]:
    done = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                           "Get-CimInstance Win32_Process | ForEach-Object { \"$($_.Name) $($_.CommandLine)\" }"],
                          capture_output=True, text=True, errors="replace", timeout=60)
    if done.returncode or not done.stdout.strip():
        raise RuntimeError("the running processes could not be read")
    return [x for x in done.stdout.splitlines() if x.lower().startswith(("python", "powershell", "conhost"))]


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def last_price(live: Path, ticker: str) -> float | None:
    try:
        with gzip.open(live / "data" / "price_history" / f"{ticker}.csv.gz", "rt", encoding="utf-8") as lines:
            rows = [line.rstrip("\n").split(",") for line in lines]
        return float(rows[-1][rows[0].index("Close")])
    except (OSError, ValueError, IndexError):
        return None


def copy_code(root: Path) -> None:
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=ROOT, capture_output=True,
                           check=True).stdout.decode("utf-8").split("\0")
    for name in names:
        if name and not name.startswith(("tests/", "rehearsal/", ".claude/")) and (ROOT / name).is_file():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, root / name)
    if (root / ".env").exists():
        raise RuntimeError("the copy holds a .env; a rehearsal never runs with real keys")


def make_python(root: Path) -> None:
    """The rehearsal's own Python at the path the launcher expects: the packages of this one, behind the guard."""
    target = root / ".venv-next"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(target)], check=True, capture_output=True)
    packages = target / "Lib" / "site-packages"
    here = next(Path(p) for p in sys.path if p.replace("\\", "/").lower().endswith("lib/site-packages"))
    (packages / "packages.pth").write_text(f"{here}\n", encoding="utf-8")
    shutil.copyfile(ROOT / "rehearsal" / "guard.py", packages / "sitecustomize.py")


PRELUDE_COMMAND = r"""
$ErrorActionPreference = "Stop"
$prelude = Join-Path $env:REHEARSAL_ROOT "rehearsal_prelude.txt"
$load = "`r`n. ([scriptblock]::Create([System.IO.File]::ReadAllText('$prelude')))`r`n"
Get-ChildItem -LiteralPath $env:REHEARSAL_ROOT -Filter *.ps1 | ForEach-Object {
    $errors = $null
    $tree = [System.Management.Automation.Language.Parser]::ParseFile($_.FullName, [ref]$null, [ref]$errors)
    if ($errors.Count) { throw "$($_.Name) does not parse" }
    $at = if ($tree.ParamBlock) { $tree.ParamBlock.Extent.EndOffset } else { 0 }
    $text = [System.IO.File]::ReadAllText($_.FullName).Insert($at, $load)
    [System.IO.File]::WriteAllText($_.FullName, $text, (New-Object System.Text.UTF8Encoding $true))
}
"""


def add_prelude(root: Path) -> None:
    """One line after the parameters of every copied script loads prelude.ps1 (PowerShell's own parser finds the place)."""
    shutil.copyfile(ROOT / "rehearsal" / "prelude.ps1", root / "rehearsal_prelude.txt")
    done = subprocess.run(["powershell.exe", "-NoProfile", "-Command", PRELUDE_COMMAND], capture_output=True, text=True,
                          errors="replace", env={**os.environ, "REHEARSAL_ROOT": str(root)})
    if done.returncode:
        raise RuntimeError(f"the copied scripts could not be prepared: {done.stderr[:300]}")


def quiet_tickers(boards: dict[str, dict[str, Any]], taken: set[str]) -> list[str]:
    """Stocks on a board that no trader proposes today: the leftover must be one, or a later entry in it looks unplanned."""
    proposed = {str(r.get("ticker")) for b in boards.values() for r in b["results"] if r.get("signal_verdict") == "candidate"}
    return sorted({str(r.get("ticker")) for b in boards.values() for r in b["results"]} - proposed - taken)


def pick(rows: list[dict[str, Any]], count: int, taken: set[str]) -> list[str]:
    """Tickers of the best candidates Koulis could approve, longs first (shorts need data a rehearsal does not fetch)."""
    out: list[str] = []
    good = [r for r in rows if r.get("signal_verdict") == "candidate" and r.get("execution_eligible") is True
            and r.get("risk_level") in ("Low", "Medium") and str(r.get("instrument_type") or "common") == "common"]
    for row in sorted(good, key=lambda r: (r.get("trade_direction") != "long", -float(r.get("signal_score") or 0))):
        if row["ticker"] not in taken and row["ticker"] not in out:
            out.append(row["ticker"])
        if len(out) == count:
            break
    return out


def next_session(day: date) -> date:
    """The day itself, or the next one with a session: a weekend's or a holiday's nightly is for the session after it."""
    for ahead in range(10):
        if trading_clock.session(day + timedelta(days=ahead)) is not None:
            return day + timedelta(days=ahead)
    raise RuntimeError(f"no session in the ten days from {day}")


def copy_data(live: Path, root: Path, day: date | None) -> Plan:
    """A small version of the last finished nightly's files: the chosen stocks' rows only, otherwise unchanged."""
    out, new = live / "output", root / "output"
    pointer = read(out / "full_research_control_plane_background_latest.json")
    if pointer.get("status") not in ("completed", "completed_review_required"):
        raise RuntimeError(f"the last nightly is '{pointer.get('status')}'; a rehearsal needs a finished one")
    finished = datetime.fromisoformat(str(pointer["finished_at"])[:19])
    plan = Plan(day=day or next_session(finished.date()), run_id=str(pointer["run_id"]))
    write(new / "full_research_control_plane_background_latest.json",
          {**pointer, "finished_at": f"{plan.day}T{finished:%H:%M:%S}"})

    boards = {a: read(out / f"{a}_strategy_latest.json") for a in AGENTS}
    registry = read(live / "data" / "paper_positions.json")
    on_board = {str(r.get("ticker")) for b in boards.values() for r in b["results"]}
    entries = {}
    for symbol, entry in sorted(registry.items()):
        price = last_price(live, symbol)
        if len(entries) < 4 and price and symbol in on_board and entry["direction"] == "long" \
                and str(entry["expires_at"])[:10] > str(plan.day + timedelta(days=1)):
            entries[symbol] = {**entry, "last_thesis_run": plan.run_id, "entry_price": price}
            plan.prices[symbol], plan.held[symbol] = price, float(entry["qty"])
    if len(entries) < 2:
        raise RuntimeError("fewer than two registered positions to rehearse with")
    plan.dropping = next(iter(entries))
    write(root / "data" / "paper_positions.json", entries)

    taken = set(registry)
    for board in boards.values():
        for ticker in pick(board["results"], 5, taken):
            price = last_price(live, ticker)
            if price:
                direction = next(r["trade_direction"] for r in board["results"]
                                 if r["ticker"] == ticker and r["signal_verdict"] == "candidate")
                plan.prices[ticker], plan.trends[ticker] = price, 1 if direction == "long" else -1
                taken.add(ticker)
    if not plan.trends:
        raise RuntimeError("no candidate on the last nightly's boards")
    plan.leftover = next(t for t in quiet_tickers(boards, taken) if last_price(live, t))
    plan.prices[plan.leftover] = last_price(live, plan.leftover)

    for agent, board in boards.items():
        write(new / f"{agent}_strategy_latest.json",
              {**board, "results": [r for r in board["results"] if r.get("ticker") in plan.prices]})
    for name in ("giannis_rule_based_latest", "petros_review_latest"):
        payload = read(out / f"{name}.json")
        write(new / f"{name}.json", {**payload, "results": [r for r in payload.get("results") or []
                                                            if r.get("ticker") in plan.prices]})
    for name in (f"fundamental_research_packet_{plan.run_id}", "market_state_latest", "market_state_evidence",
                 "results_calendar_latest", "macro_environment_latest"):
        if (out / f"{name}.json").is_file():
            shutil.copyfile(out / f"{name}.json", new / f"{name}.json")
    (root / "data" / "price_history").mkdir(parents=True)
    for ticker in [*plan.prices, "SPY"]:
        shutil.copyfile(live / "data" / "price_history" / f"{ticker}.csv.gz",
                        root / "data" / "price_history" / f"{ticker}.csv.gz")
    return plan


# ------------------------------------------------------------------ the run


class Job:
    """A Windows job: whatever the session starts ends with it, even if this program is killed."""

    def __init__(self) -> None:
        import ctypes

        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateJobObjectW.restype = ctypes.c_void_p
        self.handle = ctypes.c_void_p(self.kernel.CreateJobObjectW(None, None))
        limits = (ctypes.c_byte * 144)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, 64-bit
        ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), 144):
            raise OSError(ctypes.get_last_error(), "the job's limit could not be set")

    def add(self, process: subprocess.Popen) -> None:
        import ctypes

        if not self.kernel.AssignProcessToJobObject(self.handle, ctypes.c_void_p(int(process._handle))):
            raise OSError(ctypes.get_last_error(), "the session could not be put in its job")

    def end(self) -> None:
        self.kernel.TerminateJobObject(self.handle, 1)
        self.kernel.CloseHandle(self.handle)


def play(root: Path, live: Path, plan: Plan, speed: float, scenario: str = "normal") -> dict[str, Any]:
    start = datetime(plan.day.year, plan.day.month, plan.day.day, 8, 58, tzinfo=NY).timestamp()
    real0 = time.time()

    def now() -> datetime:
        return datetime.fromtimestamp(start + (time.time() - real0) * speed, NY)

    broker = Broker(now, plan.prices, trends=plan.trends, positions={**plan.held, plan.leftover: LEFTOVER_SHARES},
                    drops={plan.dropping: (plan.drop_at, DROP_SHARE)},
                    fail=lambda method, path: 500 if scenario == "orders_stopped" and path == "/v2/account"
                    and f"{now():%H:%M}" >= "09:34" else None)
    server = serve(broker)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("ALPACA", "APCA", "PYTHON", "ECOSYSTEM"))}
    env.update(REHEARSAL_ROOT=str(root), REHEARSAL_LIVE=str(live), REHEARSAL_PORT=str(server.server_port),
               REHEARSAL_CLOCK=f"{real0!r},{start!r},{speed!r}", PYTHONDONTWRITEBYTECODE="1")
    job, lock_held, ended, restarted = Job(), False, False, False

    def start_session() -> subprocess.Popen:
        with (root / "console.log").open("ab") as console:
            process = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(root / SCRIPT), "-DryRun"],
                cwd=root, env=env, stdout=console, stderr=subprocess.STDOUT, creationflags=0x08000000)
        try:
            job.add(process)
        except OSError:
            process.kill()  # outside its job nothing would end what it starts
            raise
        return process

    try:
        process = start_session()
        while time.time() - real0 < LIMIT_MINUTES * 60:
            if process.poll() is not None:
                ended = True
                break
            if scenario == "restart" and not restarted and f"{now():%H:%M}" >= RESTART_AT:
                job.end()  # everything stops at once, as when the computer restarts
                process.wait(30)
                job, restarted = Job(), True
                process = start_session()
            if held(live / "logs" / "afternoon_session.lock"):
                raise RuntimeError("stopped: the real afternoon session has started")
            lock_held = lock_held or held(root / "logs" / "afternoon_session.lock")
            time.sleep(1)
    finally:
        job.end()
        server.shutdown()
        server.server_close()
    logs = sorted((root / "logs").glob("afternoon_session_*.log"))
    report = root / "output" / "paper_session" / "session_report_latest.json"
    intents = root / "output" / "koulis_order_intents_latest.json"
    guard = root / "guard.log"
    return {"ended": ended, "exit_code": process.poll() if ended else None, "lock_held": lock_held,
            "minutes": round((time.time() - real0) / 60, 1),
            "log": logs[-1].read_text(encoding="utf-8-sig", errors="replace") if logs else "",
            "requests": broker.requests, "orders": list(broker.orders.values()),
            "positions": {s: p["qty"] for s, p in broker.positions.items()},
            "registry": symbols(root / "data" / "paper_positions.json"), "notices": notices(root / "notices.log"),
            "approved": approved(read(intents)) if intents.is_file() else [],
            "report_date": read(report).get("session_date") if report.is_file() else None,
            "guard": guard.read_text(encoding="utf-8").splitlines() if guard.is_file() else []}


def symbols(registry: Path) -> list[str]:
    try:
        return sorted(read(registry))
    except ValueError:
        return []


def notices(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8-sig", errors="replace").splitlines() if path.is_file() else []


def approved(intents: dict[str, Any]) -> list[str]:
    return sorted({str(r["ticker"]) for r in intents["approved_intents"]})


def unplanned(plan: Plan, orders: list[dict[str, Any]]) -> list[str]:
    """Orders that neither open a proposed position (once, on its side) nor close shares that are there."""
    shares = {**plan.held, plan.leftover: LEFTOVER_SHARES}
    opened, out = set(), []
    for o in sorted(orders, key=lambda o: o["at"]):
        symbol, sign = o["symbol"], 1 if o["side"] == "buy" else -1
        have, change = shares.get(symbol, 0.0), sign * float(o["filled_qty"] or 0)
        if abs(have) < 1e-6:
            fine = plan.trends.get(symbol) == sign and symbol not in opened
            opened.add(symbol)
        else:
            fine = sign * have < 0 and abs(change) <= abs(have) + 1e-6
        if not fine:
            out.append(f"{symbol} {o['side']} {o['at']:%H:%M} with {have:g} shares held")
        shares[symbol] = have + change
    return out


# ------------------------------------------------------------------ after


def judge(scenario: str, plan: Plan, seen: dict[str, Any]) -> list[tuple[str, bool, str]]:
    """(what must hold, whether it does, what was seen)."""
    log, checks = seen["log"], []

    def check(name: str, ok: Any, detail: Any = "") -> None:
        checks.append((name, bool(ok), str(detail)[:300]))

    def line(text: str) -> datetime | None:
        hit = next((x for x in log.splitlines() if text in x), None)
        return None if hit is None else datetime.fromisoformat(hit[:19]).replace(tzinfo=ATHENS).astimezone(NY)

    check("The session ended by itself, without an error", seen["ended"] and seen["exit_code"] == 0
          and "stopped by an error" not in log, f"exit code {seen['exit_code']}, {seen['minutes']} real minutes")
    check("The session held its lock while it ran", seen["lock_held"])
    faults = [r for r in seen["requests"] if r.get("fault")]
    check("The fake broker understood every request", not faults, faults[:2])
    bad = [g for g in seen["guard"] if "live folder" in g or "\tprogram: " in g]
    check("Nothing tried to write in the live folder or start another program", not bad, bad[:3])
    if scenario == "holiday":
        check("The holiday was recognised", line("the New York exchange is closed (holiday)"))
        check("The broker was not asked anything", not seen["requests"], len(seen["requests"]))
        check("No report was written", seen["report_date"] is None, seen["report_date"])
        return checks

    if scenario == "restart":
        check("The second start resumed the day without new orders", line("resuming without new orders"))
    if scenario == "orders_stopped":
        check("The owner was told that the new orders stopped", any("Oi nees entoles stamatisan" in n for n in seen["notices"]),
              seen["notices"][:3])
    if scenario == "broken_registry":
        check("The held positions' monitor was started all the same", line("Watching the positions already open"))
        check("No order at all was sent: nothing was closed and nothing opened", not seen["orders"], seen["orders"][:2])
        check("Every position stayed open", {*plan.held, plan.leftover} == set(seen["positions"]), sorted(seen["positions"]))
        check("The owner was told in the morning", any("PROSOCHI" in n for n in seen["notices"]), seen["notices"][:2])
        check("The broken file was left as it was", not seen["registry"], seen["registry"])
        return checks

    close = plan.close
    opening = close.replace(hour=9, minute=30)
    orders = [{**o, "at": datetime.fromisoformat(o["submitted_at"].replace("Z", "+00:00")).astimezone(NY)}
              for o in seen["orders"]]
    starting = {*plan.held, plan.leftover}
    entries = [o for o in orders if o["symbol"] not in starting
               and (o["side"] == "buy") == (plan.trends.get(o["symbol"]) == 1)]
    closes = [o for o in orders if o["symbol"] in starting]

    def short(items: list[dict[str, Any]]) -> str:
        return ", ".join(f"{o['symbol']} {o['side']} {o['at']:%H:%M} {o['status']}" for o in items) or "none"

    check("The leftover was sent to close before the open and filled at it",
          any(o["symbol"] == plan.leftover and o["at"] < opening and o["status"] == "filled" for o in closes), short(closes))
    if scenario == "orders_stopped":
        check("No new position was opened", not entries, short(entries))
    else:
        check("Traders or Miltos opened at least one position", entries, short(entries))
    if scenario == "restart":
        again = close.replace(hour=int(RESTART_AT[:2]), minute=int(RESTART_AT[3:]))
        check("No new position was opened after the restart", all(o["at"] < again for o in entries), short(entries))
    check("Every entry had Koulis's approval", {o["symbol"] for o in entries} <= set(seen["approved"]),
          f"approved {seen['approved']}")
    check("Every entry was sent from 09:35 to the close",
          all(opening + timedelta(minutes=5) <= o["at"] < close for o in entries), short(entries))
    odd = unplanned(plan, orders)
    check("Every order opened a proposed position or closed an open one", not odd, odd[:4])
    late = [o for o in orders if o["at"] >= close]
    check("No order was sent after the close", not late, short(late))
    fall = close.replace(hour=int(plan.drop_at[:2]), minute=int(plan.drop_at[3:]))
    stops = [o for o in closes if o["symbol"] == plan.dropping]
    wait = round((stops[0]["at"] - fall).total_seconds() / 60, 1) if stops else None
    check("The falling position was closed, once, within 10 minutes", len(stops) == 1 and 0 <= wait <= 10,
          f"{plan.dropping} after {wait} minutes; {len(stops)} orders")
    gone = {plan.dropping, plan.leftover} & set(seen["positions"])
    check("The falling position and the leftover are gone", not gone, sorted(gone))
    changed = [s for s, qty in plan.held.items()
               if s != plan.dropping and abs(seen["positions"].get(s, 0.0) - qty) > 1e-6]
    check("The other held positions stayed open, with the same shares", not changed, changed)
    stray = set(seen["positions"]) - set(seen["registry"])
    check("No position was left that nobody watches", not stray, sorted(stray))
    reported = line("Session report...")
    check("The report came ten minutes after the close", reported is not None and timedelta(minutes=9, seconds=50)
          <= reported - close <= timedelta(minutes=40), f"report {reported and reported.strftime('%H:%M')}, close {close:%H:%M}")
    check("The report is of the rehearsed day", seen["report_date"] == str(plan.day), seen["report_date"])
    check("Ledger and evaluation ended well", "Ledger exit 0, evaluation exit 0." in log)
    check("Jarvis ended well", "Jarvis ended with exit code 0." in log)
    return checks


def render(scenario: str, plan: Plan, seen: dict[str, Any], checks: list[tuple[str, bool, str]]) -> str:
    passed = sum(ok for _, ok, _ in checks)
    rows = [f"| {'PASS' if ok else 'FAIL'} | {name} | {detail.replace('|', '/')} |" for name, ok, detail in checks]
    steps = [x for x in seen["log"].splitlines() if x[:4].isdigit() and "T" in x[:11]]
    asked = sorted({g.split("\t", 1)[-1] for g in seen["guard"]})
    return "\n".join([f"# Rehearsal: {scenario}, {plan.day}", "", f"{passed} of {len(checks)} checks passed. No order left "
                      "this computer: the broker was a stand-in with made-up prices.", "", "| | Check | Seen |",
                      "|---|---|---|", *rows, "", "## Session log (Athens time of the rehearsal)", "", "```", *steps, "```",
                      "", "## Refused by the guard", "", *([f"- {a}" for a in asked[:20]] or ["- nothing"]), ""])


def rehearse(scenario: str, live: Path, speed: float, keep: bool) -> bool:
    folder = Path(tempfile.mkdtemp(prefix="rehearsal_")).resolve()
    try:
        print(f"[REHEARSAL] {scenario}: preparing {folder}", flush=True)
        plan = copy_data(live, folder, SCENARIOS[scenario])
        copy_code(folder)
        make_python(folder)
        add_prelude(folder)
        if scenario == "broken_registry":
            registry = folder / "data" / "paper_positions.json"
            registry.write_text(registry.read_text(encoding="utf-8")[:60], encoding="utf-8")
        print(f"[REHEARSAL] {scenario}: {plan.day}, {len(plan.trends)} candidates, {len(plan.held)} held positions, "
              f"clock x{speed:g}", flush=True)
        if scenario == "restart":
            plan.drop_at = "13:30"  # after the restart: only a monitor that came back can see it
        seen = play(folder, live, plan, speed, scenario)
        checks = judge(scenario, plan, seen)
        out = ROOT / "output" / "rehearsal"
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{datetime.now():%Y%m%d_%H%M%S}_{scenario}.md"
        path.write_text(render(scenario, plan, seen, checks), encoding="utf-8")
        for name, ok, detail in checks:
            print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"  <- {detail}"))
        print(f"[REHEARSAL] {scenario}: {sum(ok for _, ok, _ in checks)}/{len(checks)} in {seen['minutes']} min -> {path}",
              flush=True)
        return all(ok for _, ok, _ in checks)
    finally:
        if keep:
            print(f"[REHEARSAL] kept: {folder}", flush=True)
        else:
            shutil.rmtree(folder, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rehearse the afternoon session with a fake broker; no order is sent.")
    parser.add_argument("--scenario", choices=(*SCENARIOS, "all"), default="all")
    parser.add_argument("--live", type=Path, default=None, help="folder with the nightly's files (default: the main checkout)")
    parser.add_argument("--speed", type=float, default=40.0, help="how many times faster than real time the day runs")
    parser.add_argument("--keep", action="store_true", help="keep the temporary folder")
    args = parser.parse_args(argv)
    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                            capture_output=True, text=True, check=True).stdout.strip()
    live = (args.live or Path(common).parent).resolve()
    good = True
    for scenario in SCENARIOS if args.scenario == "all" else (args.scenario,):
        try:
            reason = not_now(datetime.now(ATHENS), process_lines(), live / "logs" / "afternoon_session.lock")
            if reason:
                raise RuntimeError(reason)
            good = rehearse(scenario, live, args.speed, args.keep) and good
        except RuntimeError as exc:
            print(f"[REHEARSAL] not started: {exc}")
            return 2
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
