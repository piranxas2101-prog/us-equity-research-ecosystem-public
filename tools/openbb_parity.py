"""OpenBB parity check for the 5.0 upgrade (owner 2026-12-01, docs/superpowers/specs/2026-12-01-openbb-5-upgrade-design.md).

Read-only. ``snapshot`` calls the four OpenBB calls of ``openbb_adapter`` for the same symbols and writes what they
returned; run it once under the old runtime and once under the new one. ``compare`` lists every field that differs
between the two snapshots, so a value that silently became unknown, changed units (a fraction turned into a
percentage) or a count that fell to zero is seen before the upgrade reaches Giannis or the short gate.

    python tools/openbb_parity.py snapshot --symbols-file output/babis_shortlist_latest.json --limit 30 --out old.json
    python tools/openbb_parity.py compare old.json new.json --out report.md
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

DATASETS = ("history", "share_statistics", "insider_trading", "darkpool_otc")
COUNT_FIELDS = ("open_market_buy_count", "open_market_sell_count", "recent_row_count")
KINDS = ("known_to_missing", "missing_to_known", "value_differs", "count_drop_to_zero", "scale_x100",
         "error_new", "error_fixed", "error_expected", "new_only")
# The one history error expected under OpenBB 5 (no OpenBB price provider installed): any other error stays new.
EXPECTED_ERRORS = ("is not installed with OpenBB 5 here",)


def read_symbols(path: Path, limit: int = 30) -> list[str]:
    """Symbols from a Babis shortlist file (``{"shortlist": [{"ticker": ...}]}``) or a plain JSON list."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = data.get("shortlist", []) if isinstance(data, dict) else data
    symbols: list[str] = []
    for row in rows:
        raw = (row.get("ticker") or row.get("symbol") or "") if isinstance(row, dict) else row
        symbol = str(raw).strip().upper()
        if symbol and symbol not in symbols:
            symbols.append(symbol)
        if len(symbols) >= limit:
            break
    return symbols


def _history(symbol: str) -> dict[str, Any]:
    import openbb_adapter

    frame = openbb_adapter.fetch_equity_history(symbol, 30, {"openbb_provider": "yfinance", "adjustment": "raw"})
    usable = frame.dropna(subset=["Close"])
    return {"rows": int(len(frame)), "last_date": str(usable.index[-1])[:10], "last_close": float(usable["Close"].iloc[-1])}


def _dataset(name: str, symbol: str) -> dict[str, Any]:
    import openbb_adapter

    if name == "history":
        return _history(symbol)
    if name == "share_statistics":
        values, err = openbb_adapter._fetch_share_statistics(symbol, provider="yfinance")
    elif name == "insider_trading":
        values, err = openbb_adapter._fetch_insider_activity(symbol, limit=80, lookback_days=180)
    else:
        values, err = openbb_adapter._fetch_darkpool_otc(symbol, weeks=4)
    return {"error": err} if err else values


def snapshot(symbols: list[str], pause_seconds: float = 0.5, adapter_dir: Path | None = None,
             data_root: Path | None = None) -> dict[str, Any]:
    """``adapter_dir``: where to import ``openbb_adapter`` from (the 4.7.2 one for the baseline);
    ``data_root``: the checkout whose ``cache/`` holds the SEC insider index and ticker map."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    if adapter_dir is not None:
        sys.path.insert(0, str(adapter_dir))
    import openbb_adapter

    if data_root is not None and hasattr(openbb_adapter, "_insider_inputs"):
        import insider_transactions
        import periodic_filing

        cache = Path(data_root) / "cache"
        openbb_adapter.INSIDER_INDEX_PATH = cache / "sec_insider" / insider_transactions.INDEX.name
        openbb_adapter.TICKERS_PATH = cache / periodic_filing.DEFAULT_TICKERS.name

    openbb_adapter._set_session_credentials()
    out: dict[str, Any] = {}
    for index, symbol in enumerate(symbols):
        if index:
            time.sleep(pause_seconds)
        row: dict[str, Any] = {}
        for name in DATASETS:
            try:
                row[name] = _dataset(name, symbol)
            except Exception as exc:  # noqa: BLE001 - every failure is recorded, none stops the snapshot
                row[name] = {"error": f"{type(exc).__name__}: {exc}"}
        out[symbol] = row
    return {
        "openbb_version": _openbb_version(),
        "taken_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "symbols": out,
    }


def _openbb_version() -> str:
    for name in ("openbb", "openbb-core"):  # 5.0 here installs openbb-core without the metapackage
        try:
            return f"{name} {metadata.version(name)}"
        except metadata.PackageNotFoundError:
            continue
    return "unknown"


def _known(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, float) and math.isnan(value):
        return False
    return True


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _field_kind(field: str, old: Any, new: Any, rel_tol: float) -> str | None:
    if _known(old) and not _known(new):
        return "known_to_missing"
    if not _known(old) and _known(new):
        return "missing_to_known"
    if not _known(old):
        return None
    old_num, new_num = _number(old), _number(new)
    if old_num is not None and new_num is not None:
        if field in COUNT_FIELDS and old_num > 0 and new_num == 0:
            return "count_drop_to_zero"
        if math.isclose(old_num, new_num, rel_tol=rel_tol, abs_tol=1e-12):
            return None
        if old_num != 0 and math.isclose(new_num / old_num, 100.0, rel_tol=rel_tol):
            return "scale_x100"
        return "value_differs"
    if isinstance(old, list) and isinstance(new, list):
        return None if set(map(str, old)) == set(map(str, new)) else "value_differs"
    return None if old == new else "value_differs"


def compare(old: dict[str, Any], new: dict[str, Any], rel_tol: float = 0.02) -> list[dict[str, Any]]:
    diffs: list[dict[str, Any]] = []
    old_symbols, new_symbols = old.get("symbols", {}), new.get("symbols", {})
    for symbol in sorted(old_symbols):
        for dataset in sorted(set(old_symbols[symbol]) | set(new_symbols.get(symbol, {}))):
            before = old_symbols[symbol].get(dataset) or {}
            present = (new_symbols.get(symbol) or {}).get(dataset)
            after = present or {}
            old_error, new_error = before.get("error"), after.get("error")
            if new_error and not old_error:
                expected = any(text in str(new_error) for text in EXPECTED_ERRORS)
                diffs.append({"symbol": symbol, "dataset": dataset, "field": "error", "old": None,
                              "new": new_error, "kind": "error_expected" if expected else "error_new"})
                continue
            if present is None:
                if before and not old_error:
                    diffs.append({"symbol": symbol, "dataset": dataset, "field": "error", "old": None,
                                  "new": "missing in new snapshot", "kind": "error_new"})
                continue
            if old_error and not new_error:
                diffs.append({"symbol": symbol, "dataset": dataset, "field": "error", "old": old_error,
                              "new": None, "kind": "error_fixed"})
                continue
            if old_error:
                continue
            for field in sorted(set(before) | set(after)):
                kind = _field_kind(field, before.get(field), after.get(field), rel_tol)
                if kind:
                    diffs.append({"symbol": symbol, "dataset": dataset, "field": field,
                                  "old": before.get(field), "new": after.get(field), "kind": kind})
    for symbol in sorted(set(new_symbols) - set(old_symbols)):
        diffs.append({"symbol": symbol, "dataset": "*", "field": "symbol", "old": None,
                      "new": "only in new snapshot", "kind": "new_only"})
    return diffs


def report_markdown(old: dict[str, Any], new: dict[str, Any], diffs: list[dict[str, Any]]) -> str:
    counts = Counter(d["kind"] for d in diffs)
    lines = [
        "# OpenBB parity report",
        "",
        f"- old: openbb {old.get('openbb_version')} taken {old.get('taken_at')}, {len(old.get('symbols', {}))} symbols",
        f"- new: openbb {new.get('openbb_version')} taken {new.get('taken_at')}, {len(new.get('symbols', {}))} symbols",
        "",
        "| kind | count |",
        "|---|---|",
    ]
    lines += [f"| {kind} | {counts.get(kind, 0)} |" for kind in KINDS]
    lines += ["", "| symbol | dataset | field | old | new | kind |", "|---|---|---|---|---|---|"]
    lines += [f"| {d['symbol']} | {d['dataset']} | {d['field']} | {d['old']} | {d['new']} | {d['kind']} |"
              for d in diffs]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    snap = sub.add_parser("snapshot")
    snap.add_argument("--symbols-file", type=Path, required=True)
    snap.add_argument("--limit", type=int, default=30)
    snap.add_argument("--out", type=Path, required=True)
    snap.add_argument("--adapter-dir", type=Path, default=None)
    snap.add_argument("--data-root", type=Path, default=None)
    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("old", type=Path)
    cmp_.add_argument("new", type=Path)
    cmp_.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "snapshot":
        result = snapshot(read_symbols(args.symbols_file, args.limit), adapter_dir=args.adapter_dir,
                          data_root=args.data_root)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
        ok = sum(1 for row in result["symbols"].values() if "error" not in row["share_statistics"])
        print(f"openbb {result['openbb_version']}: {len(result['symbols'])} symbols, share_statistics ok {ok}")
        return 0
    old = json.loads(args.old.read_text(encoding="utf-8"))
    new = json.loads(args.new.read_text(encoding="utf-8"))
    diffs = compare(old, new)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report_markdown(old, new, diffs), encoding="utf-8")
    print(dict(Counter(d["kind"] for d in diffs)) or "no differences")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
