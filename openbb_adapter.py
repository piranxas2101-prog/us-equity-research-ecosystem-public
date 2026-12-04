from __future__ import annotations

import os
from pathlib import Path
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pandas as pd


# OpenBB 5.0 (owner 2026-12-01): only openbb-core, -equity and -finra are installed, so no price-history provider.
OPENBB_UNSUPPORTED_PROVIDERS = {"polygon", "yfinance", "fmp", "intrinio", "tiingo"}


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(numeric):
        return None
    return numeric


def _to_int(value: Any) -> int | None:
    numeric = _to_float(value)
    if numeric is None:
        return None
    return int(numeric)


def _normalize_history(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        raise ValueError("No price history returned from OpenBB.")

    working = frame.reset_index()
    lower_map = {str(column).lower(): column for column in working.columns}
    required = {
        "date": lower_map.get("date"),
        "open": lower_map.get("open"),
        "high": lower_map.get("high"),
        "low": lower_map.get("low"),
        "close": lower_map.get("close"),
        "volume": lower_map.get("volume"),
    }
    missing = [name for name, source in required.items() if source is None and name != "volume"]
    if missing:
        raise ValueError(f"OpenBB history missing required columns: {', '.join(missing)}")

    out = pd.DataFrame(
        {
            "Date": pd.to_datetime(working[required["date"]], errors="coerce"),
            "Open": pd.to_numeric(working[required["open"]], errors="coerce"),
            "High": pd.to_numeric(working[required["high"]], errors="coerce"),
            "Low": pd.to_numeric(working[required["low"]], errors="coerce"),
            "Close": pd.to_numeric(working[required["close"]], errors="coerce"),
            "Volume": (
                pd.to_numeric(working[required["volume"]], errors="coerce")
                if required["volume"] is not None
                else pd.NA
            ),
        }
    )
    out = out.dropna(subset=["Date", "Close"]).sort_values("Date")
    if out.empty:
        raise ValueError("OpenBB history returned no usable rows.")
    return out.set_index("Date")


def _resolve_adjustment(value: Any, provider: str) -> str:
    raw = str(value or "raw").strip().lower()
    mapping = {
        "raw": "unadjusted",
        "unadjusted": "unadjusted",
        "split": "splits_only",
        "splits_only": "splits_only",
        "adjusted": "splits_and_dividends",
        "splits_and_dividends": "splits_and_dividends",
    }
    resolved = mapping.get(raw, "unadjusted")
    if provider == "yfinance" and resolved == "unadjusted":
        return "splits_only"
    return resolved


def _set_session_credentials() -> None:
    from openbb import obb

    mappings = {
        "FMP_API_KEY": "fmp_api_key",
        "POLYGON_API_KEY": "polygon_api_key",
        "FRED_API_KEY": "fred_api_key",
    }
    for env_name, target in mappings.items():
        value = os.getenv(env_name, "").strip()
        if value:
            try:
                setattr(obb.user.credentials, target, value)
            except (AttributeError, TypeError, ValueError):
                continue  # no installed provider uses this key


def fetch_equity_history(symbol: str, lookback_days: int, market_cfg: dict[str, Any], provider: str | None = None) -> pd.DataFrame:
    openbb_provider = str(provider or market_cfg.get("openbb_provider", "yfinance")).strip().lower()
    if not openbb_provider:
        openbb_provider = "yfinance"
    if openbb_provider in OPENBB_UNSUPPORTED_PROVIDERS:
        raise ValueError(
            f"OpenBB provider '{openbb_provider}' is not installed with OpenBB 5 here; use the direct "
            f"'{openbb_provider}' market-data provider instead."
        )
    from openbb import obb

    _set_session_credentials()

    end_dt = pd.Timestamp.utcnow().date()
    start_dt = end_dt - timedelta(days=max(lookback_days * 2, 365))
    params: dict[str, Any] = {
        "symbol": symbol,
        "start_date": start_dt.isoformat(),
        "end_date": end_dt.isoformat(),
        "interval": "1d",
        "provider": openbb_provider,
        "adjustment": _resolve_adjustment(market_cfg.get("adjustment", "raw"), openbb_provider),
    }
    result = obb.equity.price.historical(**params)
    return _normalize_history(result.to_dataframe())


# The fields OpenBB 4.7.2's yfinance share-statistics provider read (openbb_yfinance.models.share_statistics), read
# here straight from yfinance since the 5.0 upgrade (owner 2026-12-01: no openbb-yfinance). Fractions stay fractions.
SHARE_STATISTICS_FIELDS = {
    "outstanding_shares": "sharesOutstanding",
    "float_shares": "floatShares",
    "short_interest": "sharesShort",
    "short_percent_of_float": "shortPercentOfFloat",
    "days_to_cover": "shortRatio",
    "insider_ownership": "heldPercentInsiders",
    "institution_ownership": "heldPercentInstitutions",
    "institution_float_ownership": "institutionsFloatPercentHeld",
}


def _fetch_share_statistics(symbol: str, provider: str = "yfinance") -> tuple[dict[str, Any], str | None]:
    if str(provider or "").strip().lower() != "yfinance":
        return {}, f"Share-statistics provider '{provider}' is not available (only yfinance since OpenBB 5)."
    from yfinance import Ticker

    ticker = Ticker(symbol)
    info = dict(ticker.get_info() or {})
    try:
        holders = (ticker.get_major_holders(as_dict=True) or {}).get("Value") or {}
    except Exception:  # noqa: BLE001 - the holders table is optional; its fields stay unknown
        holders = {}
    info.update(holders)
    if info.get("sharesOutstanding") is None:
        return {}, "No yfinance share-statistics rows returned."
    stamp = _to_float(info.get("dateShortInterest"))
    out: dict[str, Any] = {
        "date": "" if not stamp else datetime.fromtimestamp(stamp, timezone.utc).date().isoformat(),
    }
    for name, field in SHARE_STATISTICS_FIELDS.items():
        out[name] = _to_float(info.get(field))
    out["institutions_count"] = _to_int(info.get("institutionsCount"))
    out["provider"] = "yfinance"
    return out, None


_INSIDER_LOCK = threading.Lock()
_INSIDER_CACHE: tuple[tuple[Any, ...], Any, dict[str, str]] | None = None
# Overrides for tools that read another checkout's cache (tools/openbb_parity.py --data-root); None = defaults.
INSIDER_INDEX_PATH: Path | None = None
TICKERS_PATH: Path | None = None


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _insider_inputs(index_path: Path | None = None, tickers_path: Path | None = None) -> tuple[Any, dict[str, str]]:
    """Our SEC insider index and ticker -> CIK map (local files, no network).

    Read once and kept while the index, its daily folder and the ticker map are unchanged (their modification
    times), so a long process sees a rebuilt index and parallel threads unpack it only once.
    """
    global _INSIDER_CACHE  # noqa: PLW0603
    import insider_transactions
    import periodic_filing

    index_path = Path(index_path or INSIDER_INDEX_PATH or insider_transactions.INDEX)
    tickers_path = Path(tickers_path or TICKERS_PATH or periodic_filing.DEFAULT_TICKERS)
    key = (str(index_path), _mtime(index_path), _mtime(index_path.parent / "daily"),
           str(tickers_path), _mtime(tickers_path))
    with _INSIDER_LOCK:
        if _INSIDER_CACHE is None or _INSIDER_CACHE[0] != key:
            source = insider_transactions.InsiderSource(index_path)
            mapping = periodic_filing.ticker_to_cik(tickers_path)
            _INSIDER_CACHE = (key, source, mapping)
        return _INSIDER_CACHE[1], _INSIDER_CACHE[2]


def _lookup_cik(mapping: dict[str, str], symbol: str) -> str | None:
    """The SEC map writes share classes with a dash (BRK-B); our symbols often use a dot (BRK.B)."""
    text = str(symbol or "").strip().upper()
    for candidate in (text, text.replace(".", "-"), text.replace("-", ".")):
        if mapping.get(candidate):
            return mapping[candidate]
    return None


# A restating Form 4/A comes days after the original; the code-review session measured the real index (2026-12-01):
# repeats of one (insider, code, dollars) cluster in the first week, later ones are mostly genuine round amounts.
AMENDMENT_GAP_DAYS = 7


def _open_market_rows(rows: list[list[Any]]) -> list[list[Any]]:
    """Drop the lines an amendment (Form 4/A, filed a few days later) restates.

    Our index keeps no form type per line, so a line whose (owner, code, dollars) was kept on an earlier filing
    day at most ``AMENDMENT_GAP_DAYS`` before is read as a restatement and counted once; a later repeat is a new
    trade. Identical lines of one filing (same day) all stay. ``insider_transactions.factors`` has the same
    double count; fixing both needs the form type in the index (separate work).
    """
    anchor: dict[tuple[str, str, float], date] = {}
    out = []
    for row in sorted(rows, key=lambda r: str(r[0])):
        key = (str(row[1]), str(row[2]), round(float(row[3]), 2))
        day = date.fromisoformat(str(row[0])[:10])
        first = anchor.get(key)
        if first is not None and first < day <= first + timedelta(days=AMENDMENT_GAP_DAYS):
            continue  # restated by an amendment
        if first is None or day != first:
            anchor[key] = day
        out.append(row)
    return out


def _fetch_insider_activity(
    symbol: str,
    limit: int = 80,
    lookback_days: int = 180,
    *,
    source: Any = None,
    mapping: dict[str, str] | None = None,
    today: date | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Form 4 open-market trades (codes P/S) from our SEC insider index (owner 2026-12-01: no openbb-sec).

    The window is the ``lookback_days`` before the index's last covered day. A missing or stale index, a window
    that starts before the index's coverage, or a symbol without a CIK is unknown (an error), never zeros; inside
    covered days no filing means no trade, a known zero. Counts are filings, dollars every line,
    ``recent_row_count`` the lines. ``limit`` is kept for the config and unused.
    """
    import insider_transactions

    if source is None or mapping is None:
        default_source, default_mapping = _insider_inputs()
        source = default_source if source is None else source
        mapping = default_mapping if mapping is None else mapping
    today = today or date.today()
    if not source.coverage:
        return {}, "SEC insider index missing (insider_transactions.py build)."
    first, last = date.fromisoformat(source.coverage[0]), date.fromisoformat(source.coverage[1])
    if (today - last).days > insider_transactions.LIVE_STALE_DAYS:
        return {}, f"SEC insider index stale: last covered day {last.isoformat()}."
    window_start = last - timedelta(days=max(30, lookback_days))
    if window_start < first:
        return {}, f"SEC insider index coverage starts {first.isoformat()}, after the window start."
    cik = _lookup_cik(mapping, symbol)
    if not cik:
        return {}, f"No SEC CIK for {symbol}."

    start_text, last_text = window_start.isoformat(), last.isoformat()
    rows = _open_market_rows([t for t in source.trades(cik) if start_text < str(t[0]) <= last_text])
    buys = [t for t in rows if t[2] == "P"]
    sells = [t for t in rows if t[2] == "S"]
    buy_value = sum(float(t[3]) for t in buys)  # dollars: every line
    sell_value = sum(float(t[3]) for t in sells)
    return {
        "provider": "sec_insider_index",
        "as_of": last_text,
        "recent_row_count": len(rows),
        # counts: filings, one per (insider, filing day), as insider_transactions.factors counts them
        "open_market_buy_count": len({(str(t[1]), str(t[0])) for t in buys}),
        "open_market_sell_count": len({(str(t[1]), str(t[0])) for t in sells}),
        "open_market_buy_value": round(buy_value, 2),
        "open_market_sell_value": round(sell_value, 2),
        "net_open_market_value": round(buy_value - sell_value, 2),
        "latest_filing_date": max((str(t[0]) for t in rows), default=None),
        "latest_transaction_date": None,  # the index keeps filing dates only
        "recent_owner_names": [],  # the index keeps owner CIKs, not names
    }, None


def _fetch_darkpool_otc(symbol: str, weeks: int = 4) -> tuple[dict[str, Any], str | None]:
    from openbb import obb

    result = obb.equity.darkpool.otc(symbol=symbol, provider="finra")
    frame = result.to_dataframe()
    if frame.empty:
        return {}, "No OpenBB OTC/dark-pool rows returned."

    working = frame.reset_index(drop=True).copy()
    if "update_date" in working.columns:
        working["update_date"] = pd.to_datetime(working["update_date"], errors="coerce")
        working = working.sort_values("update_date", ascending=False)
    subset = working.head(max(2, weeks))
    latest = subset.iloc[0].to_dict()
    latest_shares = _to_float(latest.get("share_quantity"))
    latest_trades = _to_float(latest.get("trade_quantity"))
    avg_shares = _to_float(subset["share_quantity"].astype(float).mean()) if "share_quantity" in subset.columns else None
    avg_trades = _to_float(subset["trade_quantity"].astype(float).mean()) if "trade_quantity" in subset.columns else None
    return {
        "provider": "finra",
        "latest_week_date": (
            pd.to_datetime(latest.get("update_date"), errors="coerce").date().isoformat()
            if latest.get("update_date") is not None and not pd.isna(latest.get("update_date"))
            else None
        ),
        "latest_week_shares": latest_shares,
        "latest_week_trades": latest_trades,
        "avg_recent_week_shares": avg_shares,
        "avg_recent_week_trades": avg_trades,
        "activity_ratio": None if latest_shares is None or not avg_shares else round(latest_shares / avg_shares, 3),
    }, None


def _build_smart_money_summary(
    share_stats: dict[str, Any],
    insider: dict[str, Any],
    darkpool: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    notes: list[str] = []
    score = 0.0

    institution_ownership = _to_float(share_stats.get("institution_ownership"))
    institutions_count = _to_int(share_stats.get("institutions_count"))
    short_percent_of_float = _to_float(share_stats.get("short_percent_of_float"))
    days_to_cover = _to_float(share_stats.get("days_to_cover"))
    # Unknown stays unknown: without an insider dataset these stay None, not zeros (a known zero comes from it).
    buy_count = _to_int(insider.get("open_market_buy_count"))
    sell_count = _to_int(insider.get("open_market_sell_count"))
    buy_value = _to_float(insider.get("open_market_buy_value"))
    sell_value = _to_float(insider.get("open_market_sell_value"))
    net_value = _to_float(insider.get("net_open_market_value"))
    darkpool_ratio = _to_float(darkpool.get("activity_ratio"))

    if institution_ownership is not None:
        if institution_ownership >= 0.6:
            score += 0.3
            notes.append("Institutional ownership is high.")
        elif institution_ownership <= 0.2:
            score -= 0.1
            notes.append("Institutional ownership is relatively low.")
    if institutions_count is not None and institutions_count >= 150:
        score += 0.15
        notes.append("Institutional holder count is broad.")
    insider_known = None not in (buy_count, sell_count, buy_value, sell_value)
    if insider_known and buy_count > 0 and buy_value > sell_value:
        score += 0.45
        notes.append("Recent insider open-market buying outweighs selling.")
    elif insider_known and sell_count > 0 and sell_value > buy_value:
        score -= 0.35
        notes.append("Recent insider open-market selling outweighs buying.")
    if short_percent_of_float is not None and days_to_cover is not None:
        if short_percent_of_float >= 0.08 and days_to_cover >= 3:
            score += 0.15
            notes.append("Short interest is elevated enough to matter.")
    if darkpool_ratio is not None:
        if darkpool_ratio >= 1.2:
            notes.append("Recent OTC/dark-pool activity is above its recent average.")
        elif darkpool_ratio <= 0.8:
            notes.append("Recent OTC/dark-pool activity is below its recent average.")

    signal = "neutral"
    if score >= 0.45:
        signal = "bullish"
    elif score <= -0.25:
        signal = "bearish"
    elif notes:
        signal = "mixed"

    return {
        "smart_money_signal": signal,
        "smart_money_score": round(score, 2),
        "institution_ownership": institution_ownership,
        "institutions_count": institutions_count,
        "insider_ownership": _to_float(share_stats.get("insider_ownership")),
        "institution_float_ownership": _to_float(share_stats.get("institution_float_ownership")),
        "short_percent_of_float": short_percent_of_float,
        "days_to_cover": days_to_cover,
        "open_market_buy_count": buy_count,
        "open_market_sell_count": sell_count,
        "open_market_buy_value": None if buy_value is None else round(buy_value, 2),
        "open_market_sell_value": None if sell_value is None else round(sell_value, 2),
        "net_open_market_value": None if net_value is None else round(net_value, 2),
        "darkpool_activity_ratio": darkpool_ratio,
        "darkpool_last_week_shares": _to_float(darkpool.get("latest_week_shares")),
        "darkpool_last_week_date": darkpool.get("latest_week_date"),
        "latest_insider_filing_date": insider.get("latest_filing_date"),
        "latest_insider_transaction_date": insider.get("latest_transaction_date"),
        "recent_insider_names": insider.get("recent_owner_names", []),
    }, notes


def fetch_research_context(symbol: str, research_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = research_cfg or {}
    if not bool(cfg.get("enabled", True)):
        return {
            "enabled": False,
            "status": "disabled",
            "summary": {"smart_money_signal": "unavailable", "smart_money_score": 0.0},
            "datasets": {},
            "errors": [],
        }

    _set_session_credentials()
    errors: list[str] = []
    datasets: dict[str, Any] = {}
    share_statistics_enabled = bool(cfg.get("share_statistics_enabled", True))
    insider_trading_enabled = bool(cfg.get("insider_trading_enabled", True))
    darkpool_enabled = bool(cfg.get("darkpool_enabled", True))

    if share_statistics_enabled:
        try:
            share_stats, err = _fetch_share_statistics(
                symbol, provider=str(cfg.get("share_statistics_provider", "yfinance")).strip() or "yfinance"
            )
            if err:
                errors.append(f"share_statistics: {err}")
            else:
                datasets["share_statistics"] = share_stats
        except Exception as exc:
            errors.append(f"share_statistics: {exc}")

    if insider_trading_enabled:
        try:
            insider, err = _fetch_insider_activity(
                symbol,
                limit=int(cfg.get("insider_limit", 80)),
                lookback_days=int(cfg.get("insider_lookback_days", 180)),
            )
            if err:
                errors.append(f"insider_trading: {err}")
            else:
                datasets["insider_trading"] = insider
        except Exception as exc:
            errors.append(f"insider_trading: {exc}")

    if darkpool_enabled:
        try:
            darkpool, err = _fetch_darkpool_otc(symbol, weeks=int(cfg.get("darkpool_weeks", 4)))
            if err:
                errors.append(f"darkpool_otc: {err}")
            else:
                datasets["darkpool_otc"] = darkpool
        except Exception as exc:
            errors.append(f"darkpool_otc: {exc}")

    summary, notes = _build_smart_money_summary(
        datasets.get("share_statistics", {}),
        datasets.get("insider_trading", {}),
        datasets.get("darkpool_otc", {}),
    )
    summary["smart_money_notes"] = notes

    status = "ok"
    if errors and datasets:
        status = "partial"
    elif errors and not datasets:
        status = "error"

    return {
        "enabled": True,
        "status": status,
        "summary": summary,
        "datasets": datasets,
        "errors": errors,
    }
