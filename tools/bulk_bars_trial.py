"""A small real trial of the bulk price bars (owner 2026-12-16: "Ναι, με 200"): the same symbols asked both ways.

Asks the market-data provider for a sample of the symbols Babis scans, first in batches (stage1_bulk_bars.collect), then
one by one (today's path), and compares every bar. Market data only. It writes its own report
(output/bulk_bars_trial_<stamp>.json) and nothing that a run reads; requests pass the live rate limiter, so the budget
is shared. Not while the nightly run or the afternoon session works: they use the same account's request limit.

    .venv-next\\Scripts\\python.exe tools\\bulk_bars_trial.py --live "C:\\...\\New project" --symbols 200
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import stage1_bulk_bars as bulk  # noqa: E402
import us_equity_monitor as monitor  # noqa: E402

MAX_SYMBOLS = 300


def sample(symbols: list[str], count: int) -> list[str]:
    """Spread over the whole list, one in ten a name that providers write differently (BRK.B, ABC$D)."""
    def spread(names: list[str], wanted: int) -> list[str]:
        wanted = min(wanted, len(names))
        return [names[i * (len(names) - 1) // max(1, wanted - 1)] for i in range(wanted)]

    special = spread(sorted(s for s in symbols if not s.isalpha()), count // 10)
    return sorted(special + spread(sorted(s for s in symbols if s.isalpha()), count - len(special)))


def run(symbols: list[str], market_cfg: dict[str, Any], lookback_days: int, limiter: Any, store: Path) -> dict[str, Any]:
    collected = bulk.collect(symbols, market_cfg, lookback_days, store, fetch=monitor.fetch_json_url, limiter=limiter)
    bars = bulk.BulkBars(store, collected["collected_at"])
    kinds: dict[str, int] = {}
    examples = []
    started = time.perf_counter()
    asked = 0
    for symbol in symbols:
        provider_symbol = bulk.provider_symbol_candidates(symbol, bulk.PROVIDER)[0]
        decision = limiter.permit(bulk.PROVIDER, max_interval_wait_seconds=13.0)
        if not decision.permitted:
            kinds["not_asked"] = kinds.get("not_asked", 0) + 1
            continue
        asked += 1
        try:
            single = monitor.fetch_history_alpaca(provider_symbol, lookback_days, market_cfg)
        except Exception as exc:  # noqa: BLE001 - counted; the message may carry a URL, so only its type is kept
            limiter.record_result(bulk.PROVIDER, "rate_limited" if getattr(exc, "code", None) == 429 else "failed")
            single, reason = None, type(exc).__name__
        else:
            limiter.record_result(bulk.PROVIDER, "success")
        many = bars.history(provider_symbol)
        if single is None or many is None:
            kind = "neither_has_bars" if single is None and many is None else "only_single" if many is None else "only_bulk"
            example = None if kind == "neither_has_bars" else {"reason": reason if single is None else "not in bulk"}
        else:
            kind, example = bulk._difference(single, many)
        kinds[kind] = kinds.get(kind, 0) + 1
        if example:
            examples.append({"symbol": symbol, "kind": kind, **example})
    return {"schema": "ecosystem.bulk_bars_trial.v1", "at": datetime.now(timezone.utc).isoformat(), "symbols": len(symbols),
            "bulk": {key: collected[key] for key in ("status", "with_bars", "bars", "requests", "refused", "failed",
                                                     "not_asked", "seconds")},
            "single": {"requests": asked, "seconds": round(time.perf_counter() - started, 1)},
            "comparison": kinds, "examples": examples[:50]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", type=Path, default=ROOT, help="the folder whose routes, rate limiter and settings are used")
    parser.add_argument("--symbols", type=int, default=200)
    args = parser.parse_args(argv)
    if not 1 <= args.symbols <= MAX_SYMBOLS:
        parser.error(f"--symbols: 1 to {MAX_SYMBOLS}")
    from provider_rate_limiter import DEFAULT_DB, SharedProviderRateLimiter
    from research_workflow_orchestrator import load_env

    load_env(args.live / ".env")  # never printed
    config = json.loads((args.live / "scanner_config.json").read_text(encoding="utf-8-sig"))
    routes = json.loads((args.live / "output" / bulk.ROUTES.name).read_text(encoding="utf-8-sig"))
    data_sources, _ = monitor.build_stage1_data_sources_cfg(config)
    limiter = SharedProviderRateLimiter(db_path=args.live / DEFAULT_DB.relative_to(ROOT))
    with tempfile.TemporaryDirectory() as folder:
        report = run(sample(bulk.scanned_symbols(routes), args.symbols), data_sources["market_data"],
                     int(config["scan"]["lookback_days"]), limiter, Path(folder) / "bars.sqlite3")
    path = ROOT / "output" / f"bulk_bars_trial_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    print(f"[OUTPUT] {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
