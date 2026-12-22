"""Where results live on disk. One JSON per statement, in the folder named after its state."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path

FOLDERS = ("accepted", "review", "failed", "rejected")


def atomic_write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def write_csv(result: dict, path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "description", "debit", "credit", "balance", "page"])
        for t in result["transactions"]:
            w.writerow([t["date"], t["description"], t["debit"] or "", t["credit"] or "", t["balance"] or "", t["page"]])


def _sha_at(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))["sha256"] if path.exists() else None


def output_name(out: Path, stem: str, sha: str) -> str:
    """The file's own name, unless a different document already uses it (two folders can both hold jan.pdf)."""
    for name in (stem, f"{stem}-{sha[:8]}", f"{stem}-{sha}"):
        if all(_sha_at(out / f / f"{name}.json") in (None, sha) for f in FOLDERS):
            return name
    raise AssertionError("unreachable: the full hash is unique")


def remove_others(out: Path, name: str, sha: str, keep: str) -> None:
    """A statement sits in one folder only. Clears its result from the state it was in before."""
    for folder in FOLDERS:
        p = out / folder / f"{name}.json"
        if folder != keep and _sha_at(p) == sha:
            p.unlink()
            p.with_suffix(".csv").unlink(missing_ok=True)
