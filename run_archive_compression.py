"""Store the run archive compressed by Windows (owner 2026-12-15): ``output/runs`` had reached 21 GB, ~300 MB a night.

Windows (NTFS, ``compact /exe:lzx``) keeps the file compressed on disk and gives every program the same bytes, so no
reader, manifest or hash changes; one run went from 316 MB to 38 MB on disk. The archive is the audit record, so an
original is never worked on: a copy next to it is compressed, its sha256 is compared with the original's, and only
then does it take the original's place (same name, same modification time). A run without a ``manifest.json`` is not
finished and is left alone. A file written again later simply becomes uncompressed and is picked up the next time.

    python run_archive_compression.py --dry-run
    python run_archive_compression.py        # also run by hibernate_after_run.ps1 after a finished nightly
"""
from __future__ import annotations

import argparse
import ctypes
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any

ROOT = Path(__file__).resolve().parent
MIN_BYTES = 64 * 1024  # smaller files gain nothing worth a pass
SUFFIX = ".compressing"


def disk_size(path: Path) -> int:
    """Bytes the file really takes on disk."""
    call = ctypes.WinDLL("kernel32", use_last_error=True).GetCompressedFileSizeW
    call.argtypes, call.restype = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)], ctypes.c_ulong
    high = ctypes.c_ulong(0)
    ctypes.set_last_error(0)
    low = call(str(path), ctypes.byref(high))
    if low == 0xFFFFFFFF and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    return (high.value << 32) + low


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _compact(path: Path) -> None:
    subprocess.run(["compact.exe", "/c", "/q", "/exe:lzx", str(path)], check=True, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _compress_file(path: Path) -> None:
    copy = path.with_name(path.name + SUFFIX)
    try:
        shutil.copy2(path, copy)
        _compact(copy)
        if _sha256(copy) != _sha256(path):
            raise OSError(f"the compressed copy of {path} differs; the original stays")
        os.replace(copy, path)
    finally:
        copy.unlink(missing_ok=True)


def compress(root: Path, *, dry_run: bool = False) -> dict[str, Any]:
    done = errors = before = after = 0
    for manifest in sorted((root / "output" / "runs").glob("*/manifest.json")):
        for path in sorted(p for p in manifest.parent.rglob("*") if p.is_file() and p.suffix != SUFFIX):
            try:
                size = path.stat().st_size
                if size < MIN_BYTES or disk_size(path) < size:
                    continue
                if not dry_run:
                    _compress_file(path)
                after += disk_size(path)
            except (OSError, subprocess.SubprocessError) as exc:  # e.g. held open: the next pass tries again
                print(f"[SKIP] {path}: {exc}")
                errors += 1
                continue
            done += 1
            before += size
    return {"rule": "compress_runs", "compressed": done, "errors": errors, "gb_before": round(before / 2**30, 2),
            "gb_after": round(after / 2**30, 2), "dry_run": dry_run,
            "at": datetime.now().astimezone().isoformat(timespec="seconds")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    result = compress(args.root, dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=False))
    if not args.dry_run:
        log = args.root / "data" / "retention_log.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(result, ensure_ascii=False) + "\n")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
