"""Research-only daily pipeline runner: a Python alternative to run_daily_dual_watchlist.ps1.

It runs the same scripts, with the same arguments and in the same order, as the
PowerShell orchestrator's research flow, and adds what that script lacks:

- ``plan`` shows every step without running anything;
- a state file per run (``output/pipeline_runs/<run_id>/pipeline_state.json``)
  records each step's status, duration, exit code, log and output hashes;
- ``--resume <run_id>`` reuses the steps that succeeded, retries the ones that
  failed (critical or warn-only), and refuses if reused outputs changed since.
  A resume runs with the options the run was started with (saved in its state),
  never with whatever the resume command line says. A nightly full-research run
  is resumed only through its launcher (``run_full_research_control_plane.ps1
  -ResumeRunId <run_id>``), so the run pointer, the guards and the after-run
  steps follow; a direct resume of it is refused (code review 2026-11-20);
- a lock stops two runs from overwriting each other's ``*_latest`` files.

It never submits paper or live orders: there is no trader-handoff step here.
Paper trading stays with the existing, explicit PowerShell launcher.

The PowerShell script remains the default. This runner exists so it can be
tried side by side; ``tests/test_daily_pipeline.py`` fails if the two drift.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from common import load_json
from run_manifest import git_state

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "output"
LOGS = ROOT / "logs"
# Runner state lives apart from output/runs/<run_id>/: run_manifest.py must
# create that folder itself (it refuses an existing one, so an archived run can
# never be written into twice).
STATE_DIR = OUTPUT / "pipeline_runs"
LOCK_PATH = OUTPUT / "daily_pipeline.lock"
# The nightly launcher's run pointer; read by Jarvis and fallback_research.py to tell whether the nightly completed.
NIGHTLY_POINTER = OUTPUT / "full_research_control_plane_background_latest.json"
# Set by run_full_research_control_plane.ps1 to the run id it is resuming.
LAUNCHER_ENV = "ECOSYSTEM_FULL_RESEARCH_LAUNCHER_RUN"
STATE_SCHEMA = "ecosystem.daily_pipeline_state.v1"
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
TRADER_HANDOFF_STATUS = "research_only_default"
TRADER_HANDOFF_NOTE = ("Paper submission skipped. Research-only is the safe default; "
                       "use -SubmitPaper for an explicit paper-execution request.")

BABIS = "output/babis_shortlist_latest.json"
GIANNIS = "output/giannis_rule_based_latest.json"
PETROS = "output/petros_review_latest.json"
YANKOS = "output/yankos_strategy_latest.json"
PERIKLIS = "output/periklis_strategy_latest.json"
PACKET = "output/fundamental_research_packet_latest.json"
DEEP = "output/company_deep_research_latest.json"
BACKTEST = "output/strategy_backtest_latest.json"


@dataclass(frozen=True)
class Options:
    run_id: str
    full_market: bool = False
    full_market_limit: int = 0
    locked_watchlist: str = "output/watchlist_300_locked.json"
    rebuild_lock: bool = False
    fundamental_control_plane_limit: int = 5
    meeting_duration_minutes: int = 0
    python: str = sys.executable


@dataclass
class Context:
    options: Options
    timestamp: str
    warnings: list[str] = field(default_factory=list)
    baseline: dict[str, str | None] = field(default_factory=dict)
    dry_run: bool = False  # ``plan``: build commands without writing anything

    @property
    def baseline_dir(self) -> str:
        return f"output/baseline_compare_{self.timestamp}"

    @property
    def summary_path(self) -> str:
        return f"output/dual_watchlist_summary_{self.timestamp}.md"

    @property
    def handoff_log(self) -> str:
        return f"logs/dual_watchlist_trader_handoff_{self.timestamp}.log"


@dataclass(frozen=True)
class Stage:
    name: str
    critical: bool
    command: Callable[[Context], list[str]] | None = None
    action: Callable[[Context], None] | None = None
    skip_reason: Callable[[Context], str | None] | None = None
    outputs: tuple[str, ...] = ()


class PipelineFailed(RuntimeError):
    pass


class ResumeConflict(RuntimeError):
    pass


# ---------------------------------------------------------------- stage definitions


def _py(ctx: Context, *args: str) -> list[str]:
    return [ctx.options.python, *args]


def _backup_baseline(ctx: Context) -> None:
    """Copy the previous *_latest outputs aside so the compare step can diff them."""
    for key, path in (("babis", BABIS), ("giannis", GIANNIS), ("yankos", YANKOS),
                      ("periklis", PERIKLIS), ("petros", PETROS)):
        source = ROOT / path
        if source.exists():
            target = ROOT / ctx.baseline_dir / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            ctx.baseline[key] = f"{ctx.baseline_dir}/{source.name}"
        else:
            ctx.baseline[key] = None


def locked_watchlist_tickers(ctx: Context) -> list[str]:
    """Same rules as Build-/Load-LockedWatchlist in the PowerShell script."""
    path = ROOT / ctx.options.locked_watchlist
    if ctx.options.rebuild_lock or not path.exists():
        if ctx.dry_run:
            raise PipelineFailed(f"locked watchlist will be built from {BABIS} when the run starts")
        latest = load_json(ROOT / BABIS)
        tickers: list[str] = []
        for row in (latest.get("shortlist") or [])[:300]:
            ticker = str(row.get("ticker") or "").strip()
            if ticker and ticker not in tickers:
                tickers.append(ticker)
        if not tickers:
            raise PipelineFailed(f"Could not build locked watchlist tickers from {BABIS}.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"run_timestamp": datetime.now().astimezone().isoformat(),
                                    "source_shortlist": str(ROOT / BABIS), "count": len(tickers),
                                    "tickers": tickers}, indent=2), encoding="utf-8")
    tickers = [str(item) for item in load_json(path).get("tickers") or []]
    if not tickers:
        raise PipelineFailed(f"Locked watchlist has zero tickers: {path}")
    return tickers


def _babis(ctx: Context) -> list[str]:
    common_args = ["--stage2-limit", "0", "--stage2-llm-limit", "0", "--no-stage1-llm", "--no-stage2-llm"]
    if ctx.options.full_market:
        limit = ctx.options.full_market_limit if ctx.options.full_market_limit > 0 else 2147483647
        return _py(ctx, "us_equity_monitor.py", "--config", "scanner_config.json", "pipeline", "--full-universe",
                   "--stage1-limit", str(limit), *common_args)
    tickers = locked_watchlist_tickers(ctx)
    return _py(ctx, "us_equity_monitor.py", "--config", "scanner_config.json", "pipeline",
               "--stage1-limit", str(len(tickers)), *common_args, "--tickers", *tickers)


def _compare(ctx: Context) -> list[str]:
    b = ctx.baseline
    if not b:
        raise PipelineFailed("built from the previous outputs saved by the baseline_backup step")
    args = ["compare_agent_runs.py",
            "--old-babis", b["babis"], "--new-babis", BABIS,
            "--old-giannis", b["giannis"], "--new-giannis", GIANNIS,
            "--old-yankos", b["yankos"], "--new-yankos", YANKOS,
            "--old-petros", b["petros"], "--new-petros", PETROS,
            "--baseline-label", "previous_latest_before_refresh",
            "--current-label", "fresh_scan_with_current_logic",
            "--out-json", "output/scan_compare_latest.json", "--out-md", "output/scan_compare_latest.md"]
    if b.get("periklis") and (ROOT / PERIKLIS).exists():
        args += ["--old-periklis", b["periklis"], "--new-periklis", PERIKLIS]
    return _py(ctx, *[str(item) for item in args])


def _no_baseline(ctx: Context) -> str | None:
    missing = [key for key in ("babis", "giannis", "yankos", "petros") if not ctx.baseline.get(key)]
    return "No complete baseline available for compare step." if missing else None


def _meeting(ctx: Context) -> list[str]:
    return [POWERSHELL, "-ExecutionPolicy", "Bypass", "-File", ".\\run_babis_giannis_meeting.ps1",
            "-DurationMinutes", str(ctx.options.meeting_duration_minutes),
            "-BabisFile", ".\\" + BABIS.replace("/", "\\"), "-GiannisFile", ".\\" + GIANNIS.replace("/", "\\"),
            "-YankosFile", ".\\" + YANKOS.replace("/", "\\"), "-PeriklisFile", ".\\" + PERIKLIS.replace("/", "\\"),
            "-PetrosFile", ".\\" + PETROS.replace("/", "\\"), "-CompareFile", ".\\output\\scan_compare_latest.json",
            "-OutputDir", ".\\output", "-LogDir", ".\\logs"]


def _write_summary(ctx: Context) -> None:
    """Summary, finished marker and handoff log, as the PowerShell script writes them."""
    babis = load_json(ROOT / BABIS) if (ROOT / BABIS).exists() else {}
    warnings = ctx.warnings
    label = "none" if not warnings else f"{len(warnings)} warning(s)"
    mode = "full-market" if ctx.options.full_market else ctx.options.locked_watchlist
    lines = ["# Daily Dual Watchlist Summary", "",
             f"- Run timestamp: {datetime.now().astimezone().isoformat()}", f"- Run ID: {ctx.options.run_id}",
             f"- Watchlist mode: {mode}", f"- Symbol count: {babis.get('universe_total', 'unknown')}",
             f"- Shortlist count: {babis.get('shortlist_total', 'unknown')}", f"- Pipeline warnings: {label}",
             "- Runner: daily_pipeline.py (research only)",
             f"- Trader handoff status: {TRADER_HANDOFF_STATUS}",
             f"- Stage state: output/pipeline_runs/{ctx.options.run_id}/pipeline_state.json",
             "- Action report: output/today_action_report.md"]
    if warnings:
        lines += ["", "## Pipeline Warnings", ""] + [f"- {warning}" for warning in warnings]
    (ROOT / ctx.summary_path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    (ROOT / "output" / "RUN_FINISHED_READ_ME.txt").write_text(
        "\n".join(["Research-only daily run completed (daily_pipeline.py).",
                   f"Completed at: {datetime.now().astimezone().isoformat()}", f"Mode: {mode}",
                   f"Warnings: {label}", f"Summary: {ROOT / ctx.summary_path}"]) + "\n", encoding="utf-8")
    handoff = ROOT / ctx.handoff_log
    handoff.parent.mkdir(parents=True, exist_ok=True)
    handoff.write_text(TRADER_HANDOFF_NOTE + "\n", encoding="utf-8")


def _coordination(ctx: Context) -> list[str]:
    args = ["ecosystem_coordination.py", "--run-id", ctx.options.run_id,
            "--generated-at", datetime.now().astimezone().isoformat(),
            "--trader-handoff-status", TRADER_HANDOFF_STATUS, "--summary-path", str(ROOT / ctx.summary_path)]
    for warning in ctx.warnings:
        args += ["--warning", warning]
    return _py(ctx, *args)


def _manifest(ctx: Context) -> list[str]:
    args = ["run_manifest.py", "--run-id", ctx.options.run_id]
    for config in ("scanner_config.json", "universe_eligibility_overrides.json", "trading_window_config.json"):
        args += ["--config", config]
    artifacts = [BABIS, "output/universe_eligibility_latest.json", "output/all_listed_universe_routes_latest.json",
                 "output/all_listed_instrument_observations_latest.json", GIANNIS, DEEP,
                 "output/information_ledger_latest.json", PACKET, "output/fundamental_control_plane_batch_latest.json",
                 YANKOS, PERIKLIS, "output/experiment_registry_latest.json", BACKTEST,
                 "output/macro_environment_latest.json", "output/market_state_latest.json", "output/periodic_results_latest.json", "output/earnings_journal_latest.json", "output/results_calendar_latest.json", "output/paper_learning/evaluation_latest.json", "output/sokratis_strategy_teacher_latest.json", PETROS, "output/petros_training_fundamental_only_latest.md",
                 "output/team_decision_latest.json", "output/today_action_report.md", ctx.summary_path, ctx.handoff_log]
    audit = ROOT / "output/research_only_audit_latest.json"
    if ctx.options.full_market and audit.exists() and load_json(audit).get("run_id") == ctx.options.run_id:
        artifacts.append("output/research_only_audit_latest.json")
    outbox = f"output/integration_outbox/{ctx.options.run_id}_daily_research_digest.json"
    if (ROOT / outbox).exists():
        artifacts.append(outbox)
    for artifact in artifacts:
        args += ["--artifact", artifact]
    return _py(ctx, *args)


def _check_audit(ctx: Context) -> None:
    audit = ROOT / "output/research_only_audit_latest.json"
    if audit.exists():
        payload = load_json(audit)
        if payload.get("run_id") != ctx.options.run_id or payload.get("status") != "pass":
            ctx.warnings.append("Research-only agent audit requires review.")


# The night in blocks (owner 2026-12-16). The afternoon session needs "research" and "market"; the night goes on when a
# step of the other blocks fails, except the first check.
BLOCKS = {
    "checks": "Έλεγχοι πριν ξεκινήσει",
    "collection": "Συλλογή δεδομένων για τον Babis",
    "research": "Έρευνα: Babis, Giannis, Petros, traders",
    "market": "Αγορά και ημερολόγιο αποτελεσμάτων",
    "learning": "Μάθηση",
    "reports": "Αναφορές και αρχείο",
}


@dataclass(frozen=True)
class Step:
    block: str
    does: str  # for the owner and the runbook
    after: tuple[str, ...] = ()  # the steps whose result it reads tonight
    afternoon: tuple[str, ...] = ()  # who reads its result in the afternoon session (besides the traders' files)


# In the order of build_stages; tests/test_daily_pipeline.py checks the order and the files named in the code.
STEPS = {
    "gate_unknown_data": Step("checks", "Ελέγχει το συμβόλαιο για τα άγνωστα δεδομένα"),
    "gate_personality": Step("checks", "Ελέγχει το μητρώο προσωπικοτήτων"),
    "gate_methodology": Step("checks", "Ελέγχει το μητρώο μεθοδολογίας"),
    "gate_assimilation": Step("checks", "Ελέγχει τις αναφορές αφομοίωσης"),
    "gate_personality_behavior": Step("checks", "Πρόβα συμπεριφοράς των agents"),
    "gate_playbook_assimilation": Step("checks", "Εξέταση των playbooks"),
    "baseline_backup": Step("checks", "Κρατά τα χθεσινά αποτελέσματα για σύγκριση"),
    "sec_prefetch": Step("collection", "Κατεβάζει στοιχεία SEC που λείπουν ή άλλαξαν"),
    "bulk_prices": Step("collection", "Φέρνει μαζικά τις τιμές (αν ο διακόπτης είναι ανοιχτός)"),
    "babis": Step("research", "Babis: ανακάλυψη, ταξινόμηση, δρομολόγηση", ("sec_prefetch", "bulk_prices")),
    "giannis": Step("research", "Giannis: βαθμολογία", ("babis",)),
    "information_ledger": Step("research", "Καταγράφει ποια στοιχεία είχε κάθε απόφαση", ("babis", "giannis")),
    "control_plane_batch": Step("research", "Φτιάχνει φάκελο στοιχείων για κάθε εταιρεία", ("babis",)),
    "petros": Step("research", "Petros: σύνθεση και αποτίμηση", ("babis", "giannis")),
    "deep_research": Step("research", "Βαθύτερη έρευνα στους υποψήφιους του Petros", ("petros",)),
    "fundamental_packet": Step("research", "Παγώνει το πακέτο που διαβάζουν οι traders",
                               ("babis", "giannis", "petros", "deep_research")),
    "price_history": Step("research", "Ενημερώνει την τοπική αποθήκη τιμών για τη λίστα", ("babis",)),
    "yankos": Step("research", "Yankos: σήματα μικρής διάρκειας", ("babis", "giannis", "fundamental_packet", "price_history")),
    "periklis": Step("research", "Periklis: σήματα swing", ("babis", "giannis", "fundamental_packet", "price_history")),
    "experiment_registry": Step("research", "Κλειδώνει τις προβλέψεις της ημέρας", ("giannis", "yankos", "periklis")),
    "outcome_record": Step("learning", "Καταγράφει τις σημερινές αποφάσεις για μέτρηση", ("giannis",)),
    "outcome_refresh": Step("learning", "Μετρά τι έκαναν οι παλιότερες αποφάσεις", ("outcome_record",)),
    "strategy_backtest": Step("learning", "Βαθμολογεί τις στρατηγικές", ("yankos", "periklis", "outcome_refresh")),
    "macro_environment": Step("market", "Οικονομία, αγορά και τιμές όλων των εταιρειών", afternoon=("the paper ledger", "thesis exits")),
    "market_state": Step("market", "Κατάσταση της αγοράς", ("macro_environment",), afternoon=("Koulis", "the paper ledger", "the session report", "the debate")),
    "news_watch": Step("market", "Τίτλοι για θέσεις και υποψήφιους", ("yankos", "periklis"), afternoon=("the pre-open check", "the session report", "the debate")),
    "periodic_results": Step("market", "Ποιες εταιρείες δημοσίευσαν αποτελέσματα", ("babis",)),
    "press_release_reader": Step("market", "Διαβάζει δελτία αποτελεσμάτων", ("babis", "periodic_results")),
    "earnings_journal": Step("market", "Ημερολόγιο αντιδράσεων στα αποτελέσματα", ("babis", "periodic_results", "macro_environment")),
    "sec_results_releases": Step("market", "Ανακοινώσεις αποτελεσμάτων από τη SEC", ("earnings_journal",)),
    "results_calendar": Step("market", "Πότε ανακοινώνει ποιος", ("earnings_journal", "sec_results_releases"), afternoon=("Koulis", "the multi-day monitor", "the short-gate data")),
    "sokratis": Step("learning", "Sokratis: μαθήματα για τους traders",
                     ("yankos", "periklis", "strategy_backtest", "macro_environment", "market_state", "earnings_journal")),
    "petros_train": Step("learning", "Εκπαιδεύει το μοντέλο του Petros, σε σκιά", ("petros", "outcome_refresh")),
    "compare": Step("reports", "Συγκρίνει με την προηγούμενη νύχτα",
                    ("baseline_backup", "babis", "giannis", "petros", "yankos", "periklis")),
    "meeting": Step("reports", "Κοινή αναφορά των agents", ("babis", "giannis", "petros", "yankos", "periklis", "compare")),
    "action_report": Step("reports", "Αναφορά ενεργειών της ημέρας",
                          ("babis", "giannis", "yankos", "periklis", "strategy_backtest", "meeting")),
    "summary": Step("reports", "Σύνοψη του ραν", ("babis",)),
    "coordination": Step("reports", "Κατάσταση συντονισμού", ("babis", "giannis", "petros", "yankos", "periklis", "summary")),
    "research_audit": Step("reports", "Ελέγχει ότι η έρευνα έμεινε μόνο έρευνα",
                           ("babis", "giannis", "petros", "fundamental_packet", "yankos", "periklis", "sokratis")),
    "research_audit_check": Step("reports", "Διαβάζει το αποτέλεσμα του ελέγχου", ("research_audit",)),
    "manifest": Step("reports", "Αρχειοθετεί το ραν με αποτυπώματα",
                     ("information_ledger", "control_plane_batch", "fundamental_packet", "experiment_registry", "market_state",
                      "results_calendar", "sokratis", "petros_train", "action_report", "summary", "coordination",
                      "research_audit")),
}


def readers_of(name: str) -> list[str]:
    """The steps that read, directly or through others, what ``name`` writes."""
    found = {name}
    for other, step in STEPS.items():  # in running order, so one pass is enough
        if found & set(step.after):
            found.add(other)
    return [other for other in STEPS if other in found and other != name]


def step_table() -> list[str]:
    """The table of the runbook (docs/NIGHTLY_RUNBOOK.md)."""
    critical = {stage.name for stage in build_stages() if stage.critical}
    lines = ["| Βήμα | Τι κάνει | Αν αποτύχει |", "|---|---|---|"]
    block = ""
    for name, step in STEPS.items():
        if step.block != block:
            block = step.block
            lines.append(f"| **{BLOCKS[block]}** | | |")
        lines.append(f"| `{name}` | {step.does} | {'**σταματά η νύχτα**' if name in critical else 'προειδοποίηση'} |")
    return lines


def build_stages() -> list[Stage]:
    theory = "ecosystem_theory_contract.json"
    # owner 2026-11-18 (ADR-002): only the gate that protects data and contracts stops the night; the documentation
    # gates (personality, methodology, assimilation reports, the 45-case rehearsal, the playbook exam) never change a
    # decision, so they warn here and are enforced in CI (.github/workflows/ci.yml) on every push
    return [
        Stage("gate_unknown_data", True, lambda c: _py(c, "unknown_data.py", "verify", "--contract", "unknown_data_contract.json")),
        Stage("gate_personality", False, lambda c: _py(c, "agent_personality.py", "verify", "--registry",
                                                      "agent_personality_registry.json", "--contract", theory)),
        Stage("gate_methodology", False, lambda c: _py(c, "agent_methodology.py", "verify", "--registry",
                                                      "agent_methodology_registry.json", "--contract", theory)),
        Stage("gate_assimilation", False, lambda c: _py(c, "agent_assimilation.py", "verify", "--contract", theory,
                                                       "--reports-dir", "docs/agent_reports")),
        Stage("gate_personality_behavior", False, lambda c: _py(c, "agent_personality_behavior.py", "--output-dir",
                                                               "output/personality_behavior_assimilation_gate")),
        Stage("gate_playbook_assimilation", False, lambda c: _py(c, "trader_playbook_assimilation.py", "--output-dir",
                                                                "output/playbook_assimilation_gate")),
        Stage("baseline_backup", False, action=_backup_baseline),
        # SEC companyfacts for every scanned company (owner decision 2026-10-12); never stops the run
        Stage("sec_prefetch", False, lambda c: _py(c, "companyfacts_prefetch.py"),
              skip_reason=lambda c: None if c.options.full_market else "Prefetch runs only for full-market runs."),
        # price bars for the whole scan, many symbols per request (owner 2026-12-16); does nothing while its switch
        # pipeline.stage1_bulk_bars is off, and without it Babis asks symbol by symbol as before
        Stage("bulk_prices", False, lambda c: _py(c, "stage1_bulk_bars.py"),
              skip_reason=lambda c: None if c.options.full_market else "Bulk prices run only for full-market runs."),
        Stage("babis", True, _babis, outputs=(BABIS,)),
        Stage("giannis", True, lambda c: _py(c, "giannis_rule_based_from_shortlist.py", "--shortlist", BABIS,
                                             "--out-prefix", "output/giannis_rule_based"), outputs=(GIANNIS,)),
        Stage("information_ledger", True, lambda c: _py(c, "information_ledger.py", "--babis", BABIS, "--giannis", GIANNIS,
                                                        "--out", "output/information_ledger_latest.json"),
              outputs=("output/information_ledger_latest.json",)),
        Stage("control_plane_batch", False, lambda c: _py(
            c, "fundamental_control_plane_batch.py", "--babis", BABIS, "--run-id", c.options.run_id,
            "--limit", str(c.options.fundamental_control_plane_limit),
            "--output", "output/fundamental_control_plane_batch_latest.json"),
            outputs=("output/fundamental_control_plane_batch_latest.json",)),
        Stage("petros", True, lambda c: _py(c, "petros_agent.py", "review", "--babis", BABIS, "--giannis", GIANNIS,
                                            "--out-prefix", "output/petros_review", "--no-model"), outputs=(PETROS,)),
        Stage("deep_research", True, lambda c: _py(c, "company_deep_research.py", "--petros", PETROS, "--output", DEEP,
                                                   "--markdown", "output/company_deep_research_latest.md"), outputs=(DEEP,)),
        Stage("fundamental_packet", True, lambda c: _py(c, "fundamental_research_packet.py", "--babis", BABIS,
                                                        "--giannis", GIANNIS, "--petros", PETROS, "--deep-research", DEEP,
                                                        "--out-prefix", "output/fundamental_research_packet"),
              outputs=(PACKET,)),
        Stage("price_history", False, lambda c: _py(c, "price_history_store.py", "--shortlist", BABIS)),
        Stage("yankos", True, lambda c: _py(c, "yankos_strategy_agent.py", "review", "--babis", BABIS, "--giannis", GIANNIS,
                                            "--fundamental-packet", PACKET, "--out-prefix", "output/yankos_strategy",
                                            "--agent-name", "yankos"), outputs=(YANKOS,)),
        Stage("periklis", True, lambda c: _py(c, "periklis_strategy_agent.py", "review", "--babis", BABIS,
                                              "--giannis", GIANNIS, "--fundamental-packet", PACKET,
                                              "--out-prefix", "output/periklis_strategy", "--agent-name", "periklis"),
              outputs=(PERIKLIS,)),
        Stage("experiment_registry", True, lambda c: _py(c, "experiment_registry.py", "--giannis", GIANNIS,
                                                         "--strategy", YANKOS, "--strategy", PERIKLIS,
                                                         "--horizon-days", "20", "--out-prefix", "output/experiment_registry"),
              outputs=("output/experiment_registry_latest.json",)),
        Stage("outcome_record", False, lambda c: _py(c, "outcome_tracker.py", "record", "--giannis", GIANNIS)),
        Stage("outcome_refresh", False, lambda c: _py(c, "outcome_tracker.py", "refresh")),
        Stage("strategy_backtest", False, lambda c: _py(c, "strategy_backtest.py", "build", "--out-prefix",
                                                        "output/strategy_backtest"), outputs=(BACKTEST,)),
        Stage("macro_environment", False, lambda c: _py(c, "macro_environment.py", "--update-store"),
              outputs=("output/macro_environment_latest.json",)),
        Stage("market_state", False, lambda c: _py(c, "market_state.py"), outputs=("output/market_state_latest.json",)),
        # owner 2026-11-09: headlines for held positions and candidates, read and recorded only
        Stage("news_watch", False, lambda c: _py(c, "news_watch.py", "--label", "nightly"),
              outputs=("output/news_watch_latest.json",)),
        Stage("periodic_results", False, lambda c: _py(c, "periodic_results.py"),
              outputs=("output/periodic_results_latest.json",)),
        Stage("press_release_reader", False, lambda c: _py(c, "press_release_reader.py")),
        Stage("earnings_journal", False, lambda c: _py(c, "earnings_journal.py"),
              outputs=("output/earnings_journal_latest.json",)),
        Stage("sec_results_releases", False, lambda c: _py(c, "sec_results_releases.py")),
        Stage("results_calendar", False, lambda c: _py(c, "results_calendar.py"),
              outputs=("output/results_calendar_latest.json",)),
        Stage("sokratis", False, lambda c: _py(c, "sokratis_strategy_teacher.py", "build", "--backtest", BACKTEST,
                                               "--yankos", YANKOS, "--periklis", PERIKLIS,
                                               "--out-prefix", "output/sokratis_strategy_teacher"),
              outputs=("output/sokratis_strategy_teacher_latest.json",)),
        # owner 2026-11-17: Petros's model is fundamental-only, in shadow (recorded beside decisions, no score change);
        # the legacy mixed model's training is stopped (Petros never used it, and it used trader signals and prices)
        Stage("petros_train", False, lambda c: _py(c, "petros_trainer.py", "--horizon-days", "20", "train",
                                                   "--feature-set", "fundamental_only")),
        Stage("compare", False, _compare, skip_reason=_no_baseline),
        Stage("meeting", False, _meeting),
        Stage("action_report", False, lambda c: _py(
            c, "today_action_report.py", "--babis", BABIS, "--giannis", GIANNIS,
            "--delta", "output/babis_shortlist_delta_latest.json", "--yankos", YANKOS, "--periklis", PERIKLIS,
            "--strategy-backtest", BACKTEST, "--team-decision", "output/team_decision_latest.json",
            "--output", "output/today_action_report.md"), outputs=("output/today_action_report.md",)),
        Stage("summary", False, action=_write_summary),
        Stage("coordination", False, _coordination),
        Stage("research_audit", False, lambda c: _py(c, "agent_run_audit.py", "--phase", "research_only",
                                                     "--run-id", c.options.run_id),
              skip_reason=lambda c: None if c.options.full_market else "Audit runs only for full-market runs."),
        Stage("research_audit_check", False, action=_check_audit,
              skip_reason=lambda c: None if c.options.full_market else "Audit runs only for full-market runs."),
        Stage("manifest", False, _manifest),
    ]


# ---------------------------------------------------------------- execution


def file_sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def execute(argv: list[str], log_path: Path, env: dict[str, str]) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8", errors="replace") as log:
        return subprocess.run(argv, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, check=False).returncode


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def code_commit(root: Path) -> str | None:
    """The commit of the folder the steps load their code from (None when git does not answer)."""
    return git_state(root)["commit"]


def run_pipeline(stages: list[Stage], ctx: Context, *, state_path: Path,
                 executor: Callable[[list[str], Path, dict[str, str]], int] = execute,
                 previous: dict[str, Any] | None = None, root: Path = ROOT,
                 code_version: Callable[[Path], str | None] = code_commit) -> dict[str, Any]:
    """Run stages in order, saving state after each one.

    Every step loads its code when it starts, so a change of the folder during the run mixes two versions: the commit
    is recorded at the start and at the end, and a difference is a warning (owner 2026-12-16).

    With ``previous`` (resume), stages that finished in that run are reused as
    long as their outputs still hash the same; otherwise the resume is refused.
    """
    env = {**os.environ, "ECOSYSTEM_RUN_ID": ctx.options.run_id}
    # Steps that succeeded (or were legitimately skipped) are reused on resume;
    # failed steps, including warn-only ones, run again.
    done = {item["name"]: item for item in (previous or {}).get("stages", [])
            if item.get("status") in {"completed", "skipped"}}
    if previous:
        # every reused output is checked before the state file is touched: a refused resume leaves the failed run's
        # state as it was, so it can still be read and resumed (code review 2026-11-20)
        for stage in stages:
            for path, digest in ((done.get(stage.name) or {}).get("outputs") or {}).items():
                if file_sha256(root / path) != digest:
                    raise ResumeConflict(f"{path} changed since stage '{stage.name}' finished in run "
                                         f"{ctx.options.run_id}; another run may have overwritten it. Start a new run.")
        ctx.baseline.update(previous.get("baseline") or {})
        for item in previous.get("stages", []):
            if item["name"] in done:
                ctx.warnings.extend(item.get("warnings") or [])
    state: dict[str, Any] = {"schema": STATE_SCHEMA, "run_id": ctx.options.run_id, "timestamp": ctx.timestamp,
                             "research_only": True, "paper_submission": False, "status": "running",
                             "started_at": (previous or {}).get("started_at") or _now(), "stages": [],
                             "options": saved_options(ctx.options),
                             "warnings": ctx.warnings, "baseline": ctx.baseline}
    versions: dict[str, Any] = {"start": code_version(root), "end": None}
    if previous and (earlier := previous.get("code_version")):
        versions["earlier_starts"] = [*(earlier.get("earlier_starts") or []), earlier.get("start")]
    state["code_version"] = versions
    if previous:
        state["resumed_at"] = [*(previous.get("resumed_at") or []), _now()]
    _save_state(state_path, state)
    current = ""
    try:
        for stage in stages:
            current = stage.name
            if stage.name in done:
                state["stages"].append({**done[stage.name], "reused_on_resume": True})
                continue
            _run_stage(stage, ctx, state, state_path, executor, env, root)
    except PipelineFailed:
        raise
    except BaseException as exc:
        # Ctrl+C, a closed window or anything unexpected: the state says where it stopped instead of "running"
        state.update(status="interrupted" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "failed",
                     failed_stage=current, error=f"{type(exc).__name__}: {str(exc)[:300]}", finished_at=_now())
        _save_state(state_path, state)
        raise
    versions["end"] = code_version(root)
    if None not in (versions["start"], versions["end"]) and versions["start"] != versions["end"]:
        ctx.warnings.append(f"The code changed during the run: it started with {versions['start'][:7]} and ended with "
                            f"{versions['end'][:7]}. Steps of one night used different versions.")
    state.update(status="completed_with_warnings" if ctx.warnings else "completed", finished_at=_now())
    _save_state(state_path, state)
    return state


def _run_stage(stage: Stage, ctx: Context, state: dict[str, Any], state_path: Path,
               executor: Callable[[list[str], Path, dict[str, str]], int], env: dict[str, str], root: Path) -> None:
    entry: dict[str, Any] = {"name": stage.name, "critical": stage.critical, "started_at": _now()}
    warnings_before = len(ctx.warnings)
    reason = stage.skip_reason(ctx) if stage.skip_reason else None
    started = time.monotonic()
    if reason:
        entry.update(status="skipped", reason=reason)
    else:
        try:
            if stage.action:
                stage.action(ctx)
                code = 0
            else:
                assert stage.command is not None
                log = LOGS / f"daily_pipeline_{ctx.options.run_id}_{stage.name}.log"
                entry["log"] = str(log)
                code = executor(stage.command(ctx), log, env)
        except Exception as exc:  # noqa: BLE001 - any error of one step is that step's failure, never a lost state
            code = 1
            entry["error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
        entry["exit_code"] = code
        if code == 0:
            entry["status"] = "completed"
        elif stage.critical:
            entry["status"] = "failed"
        else:
            entry["status"] = "warning"
            readers = [name for name in readers_of(stage.name) if STEPS[name].block != "reports"] if stage.name in STEPS else []
            ctx.warnings.append(f"Stage {stage.name} failed with exit code {code}. Log: {entry.get('log', '-')}"
                                + (f" It is read by: {', '.join(readers)}." if readers else "")
                                + (f" In the afternoon: {', '.join(STEPS[stage.name].afternoon)}."
                                   if stage.name in STEPS and STEPS[stage.name].afternoon else ""))
    entry["seconds"] = round(time.monotonic() - started, 1)
    entry["finished_at"] = _now()
    entry["warnings"] = ctx.warnings[warnings_before:]
    entry["outputs"] = {path: file_sha256(root / path) for path in stage.outputs if (root / path).exists()}
    state["stages"].append(entry)
    print(f"[{entry['status']:>9}] {stage.name} ({entry['seconds']}s)", flush=True)
    if entry["status"] == "failed":
        state.update(status="failed", failed_stage=stage.name, finished_at=_now())
        _save_state(state_path, state)
        raise PipelineFailed(f"Critical stage '{stage.name}' failed. Later stages were not run. "
                             f"Fix it, then continue with: {resume_hint(ctx.options.run_id)}")
    _save_state(state_path, state)


def saved_options(options: Options) -> dict[str, Any]:
    """The run's options as recorded in its state; the interpreter path is the machine's, not the run's."""
    return {key: value for key, value in asdict(options).items() if key != "python"}


def options_for_resume(previous: dict[str, Any], fallback: Options) -> tuple[Options, bool]:
    """A resume continues the run as it was started: its saved options win over the resume command line. A state
    written before options were saved (before 2026-11-20) falls back to the command line, reported as such."""
    saved = previous.get("options")
    if not isinstance(saved, dict):
        return fallback, False
    known = {f.name for f in fields(Options)} - {"python"}
    return Options(**{**{k: v for k, v in saved.items() if k in known}, "run_id": fallback.run_id,
                      "python": fallback.python}), True


def launcher_owns(run_id: str, pointer: Path | None = None) -> bool:
    """True when ``run_id`` is the nightly launcher's run: resuming it outside the launcher would leave the pointer
    saying "failed" (the afternoon's fallback research would then overwrite the resumed outputs)."""
    try:
        data = json.loads((pointer or NIGHTLY_POINTER).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get("run_id") == run_id


def resume_hint(run_id: str) -> str:
    if launcher_owns(run_id):
        return (r"powershell -ExecutionPolicy Bypass -File .\run_full_research_control_plane.ps1 "
                f"-ResumeRunId {run_id}")
    return f"daily_pipeline.py run --resume {run_id}"


class RunLock:
    """Exclusive OS-level lock; released automatically if the process dies."""

    def __init__(self, path: Path = LOCK_PATH) -> None:
        self.path = path
        self.handle: Any = None

    def __enter__(self) -> RunLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.handle.close()
            raise PipelineFailed("Another daily_pipeline run is active (lock held). Wait for it to finish.") from exc
        return self

    def __exit__(self, *exc: object) -> None:
        if self.handle:
            if os.name == "nt":
                import msvcrt
                try:
                    self.handle.seek(0)
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            self.handle.close()


# ---------------------------------------------------------------- CLI


def _options(args: argparse.Namespace, run_id: str) -> Options:
    return Options(run_id=run_id, full_market=args.full_market, full_market_limit=args.full_market_limit,
                   locked_watchlist=args.locked_watchlist, rebuild_lock=args.rebuild_lock,
                   fundamental_control_plane_limit=args.fundamental_control_plane_limit,
                   meeting_duration_minutes=args.meeting_duration_minutes)


def describe(stages: list[Stage], ctx: Context) -> list[str]:
    lines = []
    block = ""
    for number, stage in enumerate(stages, start=1):
        if stage.name in STEPS and STEPS[stage.name].block != block:
            block = STEPS[stage.name].block
            lines.append(f"-- {BLOCKS[block]}")
        kind = "critical" if stage.critical else "warn-only"
        if stage.action:
            detail = "(internal step)"
        else:
            try:
                argv = stage.command(ctx) if stage.command else []
                shown = [Path(argv[0]).name, *argv[1:]] if argv else []
                detail = " ".join(shown[:14]) + (" ..." if len(shown) > 14 else "")
            except (OSError, ValueError, KeyError, PipelineFailed) as exc:
                detail = f"(cannot build command yet: {exc})"
        lines.append(f"{number:>2}. {stage.name:<27} {kind:<9} {detail}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Research-only daily pipeline (Python alternative to the PowerShell runner).")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "run"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--full-market", action="store_true")
        cmd.add_argument("--full-market-limit", type=int, default=0)
        cmd.add_argument("--locked-watchlist", default="output/watchlist_300_locked.json")
        cmd.add_argument("--rebuild-lock", action="store_true")
        cmd.add_argument("--fundamental-control-plane-limit", type=int, default=5)
        cmd.add_argument("--meeting-duration-minutes", type=int, default=0)
        cmd.add_argument("--run-id", default="")
        if name == "run":
            cmd.add_argument("--resume", default="", help="Continue a failed run by its run id.")
    sub.add_parser("steps", help="the table of the steps, for the runbook")
    status_cmd = sub.add_parser("status")
    status_cmd.add_argument("run_id")
    args = parser.parse_args(argv)
    os.chdir(ROOT)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if args.command == "steps":
        print("\n".join(step_table()))
        return 0
    if args.command == "status":
        state = load_json(STATE_DIR / args.run_id / "pipeline_state.json")
        print(f"{state['run_id']}: {state['status']}")
        for item in state["stages"]:
            print(f"  {item['status']:>9}  {item['name']:<27} {item.get('seconds', '')}s {item.get('reason', '')}")
        return 0

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    resume_id = getattr(args, "resume", "")
    run_id = resume_id or args.run_id or f"run_{timestamp}"
    state_path = STATE_DIR / run_id / "pipeline_state.json"
    options = _options(args, run_id)
    previous = None
    if resume_id:
        if not state_path.is_file():
            print(f"[STOPPED] No saved state for run {resume_id}: {state_path}")
            return 1
        if launcher_owns(resume_id) and os.environ.get(LAUNCHER_ENV) != resume_id:
            print(f"[STOPPED] {resume_id} is the nightly launcher's run. Resume it through the launcher, so the run "
                  f"pointer, the guards and the after-run steps follow:\n  {resume_hint(resume_id)}")
            return 1
        previous = load_json(state_path)
        timestamp = previous.get("timestamp") or timestamp
        options, from_state = options_for_resume(previous, options)
        print(("Resume uses the run's own options: " if from_state else
               "[WARN] This run's state has no saved options; the command line's are used: ")
              + json.dumps(saved_options(options), ensure_ascii=False))
    ctx = Context(options=options, timestamp=timestamp)
    stages = build_stages()

    if args.command == "plan":
        ctx.dry_run = True
        print(f"Plan for {run_id} (research only, nothing is run):")
        print("\n".join(describe(stages, ctx)))
        return 0
    try:
        with RunLock():
            state = run_pipeline(stages, ctx, state_path=state_path, previous=previous)
    except (PipelineFailed, ResumeConflict) as exc:
        print(f"[STOPPED] {exc}")
        return 1
    print(f"{run_id}: {state['status']} ({len(ctx.warnings)} warning(s)). State: {state_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
