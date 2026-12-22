"""The SEC requests of Babis's scan in a line of their own (owner 2026-12-16).

For every company Babis asked for prices, then Yahoo's fields, then the SEC's recent filings, each waiting for the one
before: 32 minutes a night only for the SEC. Here one worker asks the SEC a few symbols ahead while Babis waits for the
others. It stays one request at a time, the answer (or the error) is taken at the symbol's own turn, so rules, order,
checkpoints and output are those of the plain scan. Switch: ``pipeline.stage1_sec_lane`` in scanner_config.json
(``off`` by default, ``on``).
"""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

AHEAD = 10


def switched_on(config: dict[str, Any]) -> bool:
    return str((config.get("pipeline") or {}).get("stage1_sec_lane") or "off").strip().lower() == "on"


class SecLane:
    """``fetch(symbol)`` for the symbols of the scan, in their order. ``prepare`` at the start of a symbol's turn,
    ``get`` where the plain scan would ask. Used by one thread."""

    def __init__(self, fetch: Callable[[str], Any], symbols: list[str], ahead: int = AHEAD) -> None:
        self.fetch, self.symbols, self.ahead = fetch, symbols, ahead
        self.position = {symbol: i for i, symbol in enumerate(symbols)}
        self.waiting: dict[str, Future] = {}
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sec-lane")

    def prepare(self, symbol: str) -> None:
        """Asks for this symbol and the next ones, and forgets the earlier ones nobody took."""
        start = self.position.get(symbol)
        if start is None:
            return
        for earlier in [s for s in self.waiting if self.position.get(s, -1) < start]:
            self.waiting.pop(earlier).cancel()
        for name in self.symbols[start:start + self.ahead + 1]:
            if name not in self.waiting:
                self.waiting[name] = self.worker.submit(self.fetch, name)

    def get(self, symbol: str) -> Any:
        pending = self.waiting.pop(symbol, None) or self.worker.submit(self.fetch, symbol)
        return pending.result()

    def close(self) -> None:
        self.worker.shutdown(wait=False, cancel_futures=True)
