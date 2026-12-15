"""A persisted "have I done this already?" set, so a double click or a re-delivered event never acts twice.

``claim(key)`` is True exactly once per key (across threads and processes); keep keys specific, for
example ``decide:apv-123`` or ``redraft:apv-123``. The newest 5000 keys are kept in ``<data>/once_keys.json``.
"""
from __future__ import annotations

import json
import threading

from filelock import FileLock

from .. import config

_LOCK = threading.Lock()
_KEEP = 5000


def claim(key: str) -> bool:
    path = config.load().data_dir / "once_keys.json"
    with _LOCK, FileLock(str(path) + ".lock", timeout=15):
        try:
            keys = json.loads(path.read_text(encoding="utf-8"))
            keys = keys if isinstance(keys, list) else []
        except (OSError, ValueError):
            keys = []
        if key in keys:
            return False
        keys.append(key)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(keys[-_KEEP:]), encoding="utf-8", newline="\n")
        tmp.replace(path)
    return True


def seen(key: str) -> bool:
    try:
        return key in json.loads((config.load().data_dir / "once_keys.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
