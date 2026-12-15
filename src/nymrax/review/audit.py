"""The review log: one JSON line per review in ``<data>/review_log.jsonl``."""
from __future__ import annotations

import json
import time
from typing import Any

from .. import config

_MAX = 2000


def _path():
    return config.load().data_dir / "review_log.jsonl"


def write(rec: dict[str, Any]) -> None:
    """Append a record. Never raises: a full disk must not break a review."""
    try:
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **rec}
        for k in ("piece", "fixed"):
            if isinstance(row.get(k), str) and len(row[k]) > _MAX:
                row[k] = row[k][:_MAX] + "..."
        with _path().open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except Exception:  # noqa: BLE001
        pass


def recent(n: int = 20) -> list[dict[str, Any]]:
    try:
        lines = _path().read_text(encoding="utf-8").splitlines()[-n:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out
